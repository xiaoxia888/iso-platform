"""Ported S-F006 from user source, preserving execution order."""
from ..materials import np, row_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    unique_codes = set()
    for index, row in df.iterrows():
        if row['公称直径'] <= SMALL_DIAMETER_DN:
            continue
        if row_material_matches(row, 1, 'pipe'):
            unique_codes.add(row['材料唯一码1'])
        if row_material_matches(row, 2, 'pipe'):
            unique_codes.add(row['材料唯一码2'])
    unique_codes = list(set(unique_codes))
    for code in unique_codes:
        code_rows = df[(df['材料唯一码1'] == code) | (df['材料唯一码2'] == code)]
        if code_rows.empty:
            continue
        unit_no = code_rows.iloc[0]['单元号']
        same_unit_df = df[df['单元号'] == unit_no]
        indices = same_unit_df[(same_unit_df['材料唯一码1'] == code) | (same_unit_df['材料唯一码2'] == code)].index
        if len(indices) == 2:
            coord1 = df.loc[indices[0], ['x', 'y', 'z']].to_numpy(dtype=np.float64)
            coord2 = df.loc[indices[1], ['x', 'y', 'z']].to_numpy(dtype=np.float64)
            if not (np.isfinite(coord1).all() and np.isfinite(coord2).all()):
                continue
            if all((coord1[i] != coord2[i] for i in range(3))):
                df.at[indices[0], '焊点类型'] = 'F'
                df.at[indices[1], '焊点类型'] = 'F'
                df.at[indices[0], '规则'] = 'S-F006'
                df.at[indices[1], '规则'] = 'S-F006'

    context.frame = df
