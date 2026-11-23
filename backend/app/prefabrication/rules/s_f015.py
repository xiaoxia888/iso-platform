"""Ported S-F015 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches, material_matches, pd, row_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    df_filtered = df[df['公称直径'] > SMALL_DIAMETER_DN]
    pipe_mask1 = dataframe_side_material_matches(df_filtered, 1, 'pipe')
    pipe_codes1 = df_filtered.loc[pipe_mask1, '材料唯一码1']
    pipe_mask2 = dataframe_side_material_matches(df_filtered, 2, 'pipe')
    pipe_codes2 = df_filtered.loc[pipe_mask2, '材料唯一码2']
    all_pipe_codes = pd.unique(pd.concat([pipe_codes1, pipe_codes2]).dropna())
    
    def get_elbow_other_side_status(elbow_code, current_weld_idx, df_context):
        elbow_welds = df_context[(df_context['材料唯一码1'] == elbow_code) | (df_context['材料唯一码2'] == elbow_code)]
        if len(elbow_welds) != 2:
            return None
        other_weld_idx_arr = elbow_welds.index[elbow_welds.index != current_weld_idx]
        if len(other_weld_idx_arr) == 0:
            return None
        other_weld_idx = other_weld_idx_arr[0]
        return df_context.loc[other_weld_idx, '焊点类型']
    for pipe_code in all_pipe_codes:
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
        if not (weld1['焊点类型'] == 'S' and weld2['焊点类型'] == 'S'):
            continue
        desc1_is_pipe = row_material_matches(weld1, 1, 'pipe')
        other_desc1 = weld1['描述2'] if desc1_is_pipe else weld1['描述1']
        elbow1_code = weld1['材料唯一码2'] if desc1_is_pipe else weld1['材料唯一码1']
        is_elbow1 = material_matches(other_desc1, elbow1_code, 'elbow')
        desc2_is_pipe = row_material_matches(weld2, 1, 'pipe')
        other_desc2 = weld2['描述2'] if desc2_is_pipe else weld2['描述1']
        elbow2_code = weld2['材料唯一码2'] if desc2_is_pipe else weld2['材料唯一码1']
        is_elbow2 = material_matches(other_desc2, elbow2_code, 'elbow')
        if not (is_elbow1 and is_elbow2):
            continue
        status1 = get_elbow_other_side_status(elbow1_code, weld1_idx, df)
        status2 = get_elbow_other_side_status(elbow2_code, weld2_idx, df)
        if status1 is None or status2 is None:
            continue
        modify_idx = None
        if status1 == 'S' and status2 == 'F':
            modify_idx = weld1_idx
        elif status1 == 'F' and status2 == 'S':
            modify_idx = weld2_idx
        elif status1 == 'S' and status2 == 'S':
            if pd.isna(weld1['z']) or pd.isna(weld2['z']):
                continue
            if weld1['z'] < weld2['z']:
                modify_idx = weld1_idx
            else:
                modify_idx = weld2_idx
        if modify_idx is not None:
            df.loc[modify_idx, '焊点类型'] = 'F'
            df.loc[modify_idx, '规则'] = 'S-F015'

    context.frame = df
