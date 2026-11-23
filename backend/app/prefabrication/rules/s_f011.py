"""Ported S-F011 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    mask_diam = df['公称直径'] > SMALL_DIAMETER_DN
    mask_red1 = dataframe_side_material_matches(df, 1, 'eccentric_reducer')
    mask_red2 = dataframe_side_material_matches(df, 2, 'eccentric_reducer')
    codes1 = set(df.loc[mask_diam & mask_red1, '材料唯一码1'].dropna())
    codes2 = set(df.loc[mask_diam & mask_red2, '材料唯一码2'].dropna())
    unique_codes = list(codes1.union(codes2))
    unique_codes = list(set(unique_codes))
    for code in unique_codes:
        code_rows = df[(df['材料唯一码1'] == code) | (df['材料唯一码2'] == code)]
        if code_rows.empty:
            continue
        unit_no = code_rows.iloc[0]['单元号']
        same_unit_df = df[df['单元号'] == unit_no]
        indices = same_unit_df[(same_unit_df['材料唯一码1'] == code) | (same_unit_df['材料唯一码2'] == code)].index
        if len(indices) == 2:
            diameter1 = df.loc[indices[0], '公称直径']
            diameter2 = df.loc[indices[1], '公称直径']
            if diameter1 < diameter2:
                df.at[indices[0], '焊点类型'] = 'F'
                df.at[indices[0], '规则'] = 'S-F011'
            elif diameter1 > diameter2:
                df.at[indices[1], '焊点类型'] = 'F'
                df.at[indices[1], '规则'] = 'S-F011'

    context.frame = df
