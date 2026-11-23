"""Ported S-F017 from user source, preserving execution order."""
from ..materials import row_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    unique_material_codes = set()
    for index, row in df.iterrows():
        if row['公称直径'] > SMALL_DIAMETER_DN and row_material_matches(row, 1, 'elbow'):
            unique_material_codes.add(str(row['材料唯一码1']))
    for index, row in df.iterrows():
        if row['公称直径'] > SMALL_DIAMETER_DN and row_material_matches(row, 2, 'elbow'):
            unique_material_codes.add(str(row['材料唯一码2']))
    if row_material_matches(row, 1, 'pipe'):
        material_code = row['材料唯一码1']
    elif row_material_matches(row, 2, 'pipe'):
        material_code = row['材料唯一码2']
    for material_code in unique_material_codes:
        code_rows = df[(df['材料唯一码1'] == material_code) | (df['材料唯一码2'] == material_code)]
        if code_rows.empty:
            continue
        unit_no = code_rows.iloc[0]['单元号']
        same_unit_df = df[df['单元号'] == unit_no]
        search_result = same_unit_df[(same_unit_df['材料唯一码1'] == material_code) | (same_unit_df['材料唯一码2'] == material_code)]
        if len(search_result) == 2:
            quantity1 = search_result.iloc[0]['数量1'] if row_material_matches(search_result.iloc[0], 1, 'pipe') else search_result.iloc[0]['数量2']
            quantity2 = search_result.iloc[1]['数量1'] if row_material_matches(search_result.iloc[1], 1, 'pipe') else search_result.iloc[1]['数量2']
            diameter1 = search_result.iloc[0]['公称直径']
            diameter2 = search_result.iloc[1]['公称直径']
            if search_result.iloc[0]['焊点类型'] == 'S' and search_result.iloc[1]['焊点类型'] == 'S':
                if float(quantity1) + 0.002 * diameter1 >= 2.5 and float(quantity2) + 0.002 * diameter2 >= 2.5:
                    if float(quantity1) < float(quantity2):
                        df.at[search_result.index[0], '焊点类型'] = 'F'
                        df.at[search_result.index[0], '规则'] = 'S-F017'
                    else:
                        df.at[search_result.index[1], '焊点类型'] = 'F'
                        df.at[search_result.index[1], '规则'] = 'S-F017'

    context.frame = df
