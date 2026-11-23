"""Ported S-F025 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches, material_matches, pd

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    df_pipes = df[df['公称直径'] > SMALL_DIAMETER_DN].copy()
    pipe_mask1 = dataframe_side_material_matches(df_pipes, 1, 'pipe')
    pipe_mask2 = dataframe_side_material_matches(df_pipes, 2, 'pipe')
    pipe_codes1 = df_pipes.loc[pipe_mask1, '材料唯一码1']
    pipe_codes2 = df_pipes.loc[pipe_mask2, '材料唯一码2']
    all_pipe_codes_025 = pd.unique(pd.concat([pipe_codes1, pipe_codes2]).dropna())
    for pipe_code in all_pipe_codes_025:
        code_rows = df[(df['材料唯一码1'] == pipe_code) | (df['材料唯一码2'] == pipe_code)]
        if code_rows.empty:
            continue
        unit_no = code_rows.iloc[0]['单元号']
        same_unit_df = df[df['单元号'] == unit_no]
        pipe_welds = same_unit_df[(same_unit_df['材料唯一码1'] == pipe_code) | (same_unit_df['材料唯一码2'] == pipe_code)]
        if len(pipe_welds) != 2:
            continue
        weld1_idx, weld2_idx = (pipe_welds.index[0], pipe_welds.index[1])
        weld1, weld2 = (df.loc[weld1_idx], df.loc[weld2_idx])
        z1, z2 = (weld1['z'], weld2['z'])
        x1, x2 = (weld1['x'], weld2['x'])
        y1, y2 = (weld1['y'], weld2['y'])
        if any((pd.isna(value) for value in (x1, y1, z1, x2, y2, z2))):
            continue
        if abs(z1 - z2) > 50:
            continue
        dx = abs(x1 - x2)
        dy = abs(y1 - y2)
        if dx <= 50 or dy <= 50:
            continue
        if abs(dx - dy) <= 50:
            continue
        if weld1['材料唯一码1'] == pipe_code:
            other_desc1 = weld1['描述2']
            other_code1 = weld1['材料唯一码2']
            other_unit1 = weld1['单位2']
        else:
            other_desc1 = weld1['描述1']
            other_code1 = weld1['材料唯一码1']
            other_unit1 = weld1['单位1']
        if weld2['材料唯一码1'] == pipe_code:
            other_desc2 = weld2['描述2']
            other_code2 = weld2['材料唯一码2']
            other_unit2 = weld2['单位2']
        else:
            other_desc2 = weld2['描述1']
            other_code2 = weld2['材料唯一码1']
            other_unit2 = weld2['单位1']
        is_elbow1 = material_matches(other_desc1, other_code1, 'elbow')
        is_elbow2 = material_matches(other_desc2, other_code2, 'elbow')
        if not (is_elbow1 and is_elbow2):
            continue
        elbow1_code = other_code1
        elbow2_code = other_code2
        elbow1_welds = same_unit_df[(same_unit_df['材料唯一码1'] == elbow1_code) | (same_unit_df['材料唯一码2'] == elbow1_code)]
        elbow2_welds = same_unit_df[(same_unit_df['材料唯一码1'] == elbow2_code) | (same_unit_df['材料唯一码2'] == elbow2_code)]
        if len(elbow1_welds) != 2 or len(elbow2_welds) != 2:
            continue
    
        def check_elbow_connected_to_pipes(elbow_code, elbow_welds_df, current_weld_idx, unit_df):
            other_weld_idx = elbow_welds_df.index[elbow_welds_df.index != current_weld_idx][0]
            other_weld = unit_df.loc[other_weld_idx]
            if other_weld['材料唯一码1'] == elbow_code:
                other_end_desc = other_weld['描述2']
                other_end_code = other_weld['材料唯一码2']
            else:
                other_end_desc = other_weld['描述1']
                other_end_code = other_weld['材料唯一码1']
            is_pipe = material_matches(other_end_desc, other_end_code, 'pipe')
            return is_pipe
        elbow1_both_pipes = check_elbow_connected_to_pipes(elbow1_code, elbow1_welds, weld1_idx, same_unit_df)
        elbow2_both_pipes = check_elbow_connected_to_pipes(elbow2_code, elbow2_welds, weld2_idx, same_unit_df)
        elbow_to_modify = None
        if elbow1_both_pipes and elbow2_both_pipes:
            elbow1_z = df.loc[elbow1_welds.index[0], 'z']
            elbow2_z = df.loc[elbow2_welds.index[0], 'z']
            if pd.isna(elbow1_z) or pd.isna(elbow2_z):
                continue
            elbow_to_modify = elbow1_code if elbow1_z <= elbow2_z else elbow2_code
        elif elbow1_both_pipes and (not elbow2_both_pipes):
            elbow_to_modify = elbow1_code
        elif not elbow1_both_pipes and elbow2_both_pipes:
            elbow_to_modify = elbow2_code
        else:
            continue
        if elbow_to_modify == elbow1_code:
            for elbow_idx in elbow1_welds.index:
                df.loc[elbow_idx, '焊点类型'] = 'F'
                df.loc[elbow_idx, '规则'] = 'S-F025'
        else:
            for elbow_idx in elbow2_welds.index:
                df.loc[elbow_idx, '焊点类型'] = 'F'
                df.loc[elbow_idx, '规则'] = 'S-F025'

    context.frame = df
