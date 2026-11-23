"""Ported S-F022 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches, row_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn
    ENABLE_SMALL_DIAMETER_PREFAB = context.settings.small_bore_mode == 'all'

    if not ENABLE_SMALL_DIAMETER_PREFAB:
        small_diameter_condition = df['公称直径'] <= SMALL_DIAMETER_DN
        df.loc[small_diameter_condition, '焊点类型'] = 'F'
    filtered_df = df.copy()
    condition = dataframe_side_material_matches(filtered_df, 1, 'branch_outlet') | dataframe_side_material_matches(filtered_df, 2, 'branch_outlet')
    active_condition = condition
    df.loc[filtered_df[active_condition].index, '焊点类型'] = 'F'
    df.loc[filtered_df[active_condition].index, '规则'] = 'S-F022'
    additional_condition = (filtered_df.loc[active_condition, '焊接类型'] == 'boss') | (filtered_df.loc[active_condition, '焊接类型'] == 'olet')
    df.loc[filtered_df[active_condition].loc[additional_condition].index, '焊点类型'] = 'S'
    filtered_df = filtered_df[active_condition & ((filtered_df['焊接类型'] == 'boss') | (filtered_df['焊接类型'] == 'olet'))]
    for index, row in filtered_df.iterrows():
        material_code = None
        if row_material_matches(row, 1, 'pipe'):
            material_code = row['材料唯一码1']
        elif row_material_matches(row, 2, 'pipe'):
            material_code = row['材料唯一码2']
        if material_code:
            unit_no = row['单元号']
            same_unit_df = df[df['单元号'] == unit_no]
            matched_df = same_unit_df[(same_unit_df['材料唯一码1'] == material_code) | (same_unit_df['材料唯一码2'] == material_code)]
            max_diameter = matched_df['公称直径'].max()
            max_diameter_rows = matched_df[matched_df['公称直径'] == max_diameter]
            if len(max_diameter_rows) == 2:
                if all(max_diameter_rows['焊点类型'] == 'F'):
                    df.loc[index, '焊点类型'] = 'F'

    context.frame = df
