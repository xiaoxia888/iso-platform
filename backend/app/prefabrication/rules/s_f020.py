"""Ported S-F020 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches, pd, re, row_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    condition = (dataframe_side_material_matches(df, 1, 'pipe') & dataframe_side_material_matches(df, 2, 'flange') | dataframe_side_material_matches(df, 1, 'flange') & dataframe_side_material_matches(df, 2, 'pipe')) & (df['公称直径'] > SMALL_DIAMETER_DN) & (df['规则'] != 'S-F010')
    filtered_rows = df[condition]
    for index, row in filtered_rows.iterrows():
        if row_material_matches(row, 2, 'pipe'):
            material_code = row['材料唯一码2']
        elif row_material_matches(row, 1, 'pipe'):
            material_code = row['材料唯一码1']
        else:
            continue
        unit_no = row['单元号']
        same_unit_df = df[df['单元号'] == unit_no]
        matched_rows = same_unit_df[(same_unit_df['材料唯一码1'] == material_code) | (same_unit_df['材料唯一码2'] == material_code)]
        if len(matched_rows) == 1:
            df.at[index, '焊点类型'] = 'S'
            df.at[index, '规则'] = 'S-F020'
    condition = (dataframe_side_material_matches(df, 1, 'pipe') & dataframe_side_material_matches(df, 2, 'flange') | dataframe_side_material_matches(df, 1, 'flange') & dataframe_side_material_matches(df, 2, 'pipe')) & (df['公称直径'] > SMALL_DIAMETER_DN) & (df['规则'] != 'S-F010')
    filtered_rows = df[condition]
    for index, row in filtered_rows.iterrows():
        if row_material_matches(row, 2, 'pipe'):
            material_code = row['材料唯一码2']
        elif row_material_matches(row, 1, 'pipe'):
            material_code = row['材料唯一码1']
        else:
            continue
        unit_no = row['单元号']
        same_unit_df = df[df['单元号'] == unit_no]
        matched_rows = same_unit_df[(same_unit_df['材料唯一码1'] == material_code) | (same_unit_df['材料唯一码2'] == material_code)]
        if len(matched_rows) == 1:
            df.at[index, '焊点类型'] = 'S'
            df.at[index, '规则'] = 'S-F020'
    diameter_filtered_df = df[(df['公称直径'] > SMALL_DIAMETER_DN) & (df['规则'] != 'S-F010')].copy()
    for pipeline_number in diameter_filtered_df['管线号'].unique():
        pipeline_rows = diameter_filtered_df[diameter_filtered_df['管线号'] == pipeline_number]
        pipeline_rows = pipeline_rows.copy()
        pipeline_rows['焊点编号_数值'] = None
        for idx, row in pipeline_rows.iterrows():
            try:
                if pd.notna(row['焊点编号']):
                    weld_id_str = str(row['焊点编号'])
                    match = re.match('^(\\d+)', weld_id_str)
                    if match:
                        pipeline_rows.at[idx, '焊点编号_数值'] = int(match.group(1))
            except:
                pass
        pipeline_rows = pipeline_rows.dropna(subset=['焊点编号_数值'])
        if pipeline_rows.empty:
            continue
        pipeline_rows_sorted = pipeline_rows.sort_values(by='焊点编号_数值', ascending=False)
        if len(pipeline_rows_sorted) == 0:
            continue
        max_row = pipeline_rows_sorted.iloc[0]
        if len(pipeline_rows_sorted) > 1:
            second_max_row = pipeline_rows_sorted.iloc[1]
        else:
            second_max_row = None
        if row_material_matches(max_row, 1, 'pipe'):
            material_code = max_row['材料唯一码1']
            matched_rows = diameter_filtered_df[(diameter_filtered_df['材料唯一码1'] == material_code) | (diameter_filtered_df['材料唯一码2'] == material_code)]
            if len(matched_rows) == 1 and matched_rows.iloc[0]['数量1'] < 12:
                if second_max_row is not None and second_max_row['焊点类型'] == 'F':
                    max_index = max_row.name
                    df.at[max_index, '焊点类型'] = 'S'
                    df.at[max_index, '规则'] = 'S-F020'
        elif row_material_matches(max_row, 2, 'pipe'):
            material_code = max_row['材料唯一码2']
            matched_rows = diameter_filtered_df[(diameter_filtered_df['材料唯一码1'] == material_code) | (diameter_filtered_df['材料唯一码2'] == material_code)]
            if len(matched_rows) == 1 and matched_rows.iloc[0]['数量2'] < 12:
                if second_max_row is not None and second_max_row['焊点类型'] == 'F':
                    max_index = max_row.name
                    df.at[max_index, '焊点类型'] = 'S'
                    df.at[max_index, '规则'] = 'S-F020'

    context.frame = df
