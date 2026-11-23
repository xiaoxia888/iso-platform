"""Ported S-F023 from user source, preserving execution order."""
from ..materials import NPT_OR_PVC_DESC_PATTERN, dataframe_side_material_matches, description_series_matches, pd

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn
    parse_and_round_coordinates = context.shared['parse_coordinates']
    rounded_法兰_coordinates = context.shared['equipment_coordinates']

    filtered_df_initial = df[(df['公称直径'] <= SMALL_DIAMETER_DN) & (df['规则'] != 'S-F022')].copy()
    filtered_df_initial.loc[:, ['焊点类型', '规则']] = ['S', 'S-F023s']
    df.loc[filtered_df_initial.index, ['焊点类型', '规则']] = filtered_df_initial[['焊点类型', '规则']]
    filtered_df = df[(df['公称直径'] <= SMALL_DIAMETER_DN) & (df['规则'] != 'S-F022')].copy()
    condition = ((filtered_df['焊接类型'] == 'scw') | (filtered_df['焊接类型'] == 'seton')) & (filtered_df['焊点类型'] == 'S')
    filtered_df.loc[condition, ['焊点类型', '规则']] = ['F', 'S-F009']
    mask = description_series_matches(filtered_df['描述1'], NPT_OR_PVC_DESC_PATTERN) | description_series_matches(filtered_df['描述2'], NPT_OR_PVC_DESC_PATTERN)
    filtered_df.loc[mask, ['焊点类型', '规则']] = ['F', 'S-F009']
    condition = pd.isna(filtered_df['焊接材料1']) | pd.isna(filtered_df['焊接材料2'])
    filtered_df.loc[condition, ['焊点类型', '规则']] = ['F', 'S-F005']
    mask = dataframe_side_material_matches(filtered_df, 1, 'pipe') & dataframe_side_material_matches(filtered_df, 2, 'pipe')
    filtered_df.loc[mask, ['焊点类型', '规则']] = ['F', 'S-F004']
    valve_mask = dataframe_side_material_matches(filtered_df, 1, 'valve') | dataframe_side_material_matches(filtered_df, 2, 'valve')
    filtered_df.loc[valve_mask, ['焊点类型', '规则']] = ['F', 'S-F007']
    device_flange_coordinate_set = set(rounded_法兰_coordinates)
    device_port_mask = filtered_df['焊点位置'].apply(lambda coord: parse_and_round_coordinates(coord) in device_flange_coordinate_set)
    filtered_df.loc[device_port_mask, ['焊点类型', '规则']] = ['F', 'S-F010']
    current_pipeline = None
    consecutive_s_count = 0
    for index, row in filtered_df.iterrows():
        if row['焊点类型'] == 'S':
            if row['规则'] == 'S-F022':
                current_pipeline = None
                consecutive_s_count = 0
                continue
            if current_pipeline != row['管线号']:
                current_pipeline = row['管线号']
                consecutive_s_count = 1
            else:
                consecutive_s_count += 1
            if consecutive_s_count % 2 == 0:
                filtered_df.at[index, '焊点类型'] = 'F'
                filtered_df.at[index, '规则'] = 'S-F023f'
        else:
            current_pipeline = None
            consecutive_s_count = 0
    df.loc[filtered_df.index, filtered_df.columns] = filtered_df

    context.frame = df
