"""Ported S-F021-1 from user source, preserving execution order."""
from ..materials import pd, row_material_matches

def apply(context):
    df = context.frame

    s_f010_df = df[df['规则'] == 'S-F010'].copy()
    exclude_rules = ['S-F006', 'S-F007', 'S-F008', 'S-F009', 'S-F010', 'S-F010-1', 'S-F004', 'S-F004-1']
    for index, row in s_f010_df.iterrows():
        adjacent_component_code = None
        if row_material_matches(row, 1, 'flange') or pd.isna(row['描述1']):
            adjacent_component_code = row['材料唯一码2']
        elif row_material_matches(row, 2, 'flange') or pd.isna(row['描述2']):
            adjacent_component_code = row['材料唯一码1']
        if pd.notna(adjacent_component_code):
            unit_no = row['单元号']
            same_unit_df = df[df['单元号'] == unit_no]
            matched_rows = same_unit_df[(same_unit_df['材料唯一码1'] == adjacent_component_code) | (same_unit_df['材料唯一码2'] == adjacent_component_code)]
            if len(matched_rows) == 2:
                other_row_index = matched_rows.index[matched_rows.index != index][0]
                other_row = df.loc[other_row_index]
                if other_row['焊点类型'] == 'F' and other_row['规则'] not in exclude_rules:
                    df.loc[other_row_index, '焊点类型'] = 'S'
                    df.loc[other_row_index, '规则'] = 'S-F021-1'

    context.frame = df
