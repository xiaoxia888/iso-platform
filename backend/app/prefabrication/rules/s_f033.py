"""Ported S-F033 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    diameter_mask = df['公称直径'] > SMALL_DIAMETER_DN
    bw_mask = df['焊接类型'].str.upper() == 'BW'
    pipe_mask = dataframe_side_material_matches(df, 1, 'pipe') & dataframe_side_material_matches(df, 2, 'pipe')
    pre_mask = diameter_mask & bw_mask & pipe_mask
    candidate_indices = df[pre_mask].index
    connection_weld_indices = []
    for idx in candidate_indices:
        row = df.loc[idx]
        code1 = row['材料唯一码1']
        code2 = row['材料唯一码2']
        unit_no = row['单元号']
        code1_other_welds = df[(df['单元号'] == unit_no) & ((df['材料唯一码1'] == code1) | (df['材料唯一码2'] == code1)) & (df.index != idx)]
        code2_other_welds = df[(df['单元号'] == unit_no) & ((df['材料唯一码1'] == code2) | (df['材料唯一码2'] == code2)) & (df.index != idx)]
        pipe_no1 = None
        pipe_no2 = None
        if not code1_other_welds.empty:
            pipe_no1 = code1_other_welds.iloc[0]['管线号']
        if not code2_other_welds.empty:
            pipe_no2 = code2_other_welds.iloc[0]['管线号']
        if (pipe_no1 is not None and pipe_no2 is not None) and pipe_no1 != pipe_no2:
            connection_weld_indices.append(idx)
    processed_indices = set()
    for conn_idx in connection_weld_indices:
        if conn_idx in processed_indices:
            continue
        conn_row = df.loc[conn_idx]
        pipe_code1 = conn_row['材料唯一码1']
        pipe_code2 = conn_row['材料唯一码2']
        unit_no = conn_row['单元号']
        same_unit_df = df[df['单元号'] == unit_no]
        pipe1_welds = same_unit_df[(same_unit_df['材料唯一码1'] == pipe_code1) | (same_unit_df['材料唯一码2'] == pipe_code1)]
        if len(pipe1_welds) == 2:
            other_pipe1_idx = pipe1_welds.index[pipe1_welds.index != conn_idx]
            if len(other_pipe1_idx) == 1:
                other_idx = other_pipe1_idx[0]
                if other_idx not in processed_indices:
                    df.loc[other_idx, '焊点类型'] = 'F'
                    df.loc[other_idx, '规则'] = 'S-F033'
                    processed_indices.add(other_idx)
        pipe2_welds = same_unit_df[(same_unit_df['材料唯一码1'] == pipe_code2) | (same_unit_df['材料唯一码2'] == pipe_code2)]
        if len(pipe2_welds) == 2:
            other_pipe2_idx = pipe2_welds.index[pipe2_welds.index != conn_idx]
            if len(other_pipe2_idx) == 1:
                other_idx = other_pipe2_idx[0]
                if other_idx not in processed_indices:
                    df.loc[other_idx, '焊点类型'] = 'F'
                    df.loc[other_idx, '规则'] = 'S-F033'
                    processed_indices.add(other_idx)
        processed_indices.add(conn_idx)

    context.frame = df
