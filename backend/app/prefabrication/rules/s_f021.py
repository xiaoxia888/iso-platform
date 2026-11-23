"""Ported S-F021 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches, pd

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    filtered_df = df[df['公称直径'] > SMALL_DIAMETER_DN].copy()
    mask_弯头1 = dataframe_side_material_matches(filtered_df, 1, 'elbow')
    mask_弯头2 = dataframe_side_material_matches(filtered_df, 2, 'elbow')
    materials = set(filtered_df.loc[mask_弯头1, '材料唯一码1']).union(filtered_df.loc[mask_弯头2, '材料唯一码2'])
    exclude_rules = ['S-F006', 'S-F007', 'S-F008', 'S-F009', 'S-F010', 'S-F010-1', 'S-F004', 'S-F004-1']
    for material in materials:
        code_rows = filtered_df[(filtered_df['材料唯一码1'] == material) | (filtered_df['材料唯一码2'] == material)]
        if code_rows.empty:
            continue
        unit_no = code_rows.iloc[0]['单元号']
        same_unit_df = filtered_df[filtered_df['单元号'] == unit_no]
        mask_material = (same_unit_df['材料唯一码1'] == material) | (same_unit_df['材料唯一码2'] == material)
        matching_rows = same_unit_df[mask_material]
        if len(matching_rows) == 2 and all(matching_rows['焊点类型'] == 'F'):
            row_1, row_2 = (matching_rows.iloc[0], matching_rows.iloc[1])
            rule_1_in_exclude = row_1['规则'] in exclude_rules
            rule_2_in_exclude = row_2['规则'] in exclude_rules
            if not rule_1_in_exclude and (not rule_2_in_exclude):
                if pd.isna(row_1['z']) or pd.isna(row_2['z']):
                    continue
                row_to_update = row_1 if row_1['z'] < row_2['z'] else row_2
            elif rule_1_in_exclude and (not rule_2_in_exclude):
                row_to_update = row_2
            elif not rule_1_in_exclude and rule_2_in_exclude:
                row_to_update = row_1
            else:
                continue
            df.loc[row_to_update.name, '焊点类型'] = 'S'
            df.loc[row_to_update.name, '规则'] = 'S-F021'

    context.frame = df
