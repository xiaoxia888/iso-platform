"""Ported S-F003 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches, material_matches, np, pd, row_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    df_tees = df[df['公称直径'] > SMALL_DIAMETER_DN].copy()
    mask1 = dataframe_side_material_matches(df_tees, 1, 'tee')
    mask2 = dataframe_side_material_matches(df_tees, 2, 'tee')
    codes1 = df_tees.loc[mask1, '材料唯一码1']
    codes2 = df_tees.loc[mask2, '材料唯一码2']
    unique_codes = pd.unique(pd.concat([codes1, codes2]).dropna())
    for code in unique_codes:
        code_rows = df[(df['材料唯一码1'] == code) | (df['材料唯一码2'] == code)]
        if code_rows.empty:
            continue
        unit_no = code_rows.iloc[0]['单元号']
        same_unit_df = df[df['单元号'] == unit_no]
        indices = same_unit_df.index[(same_unit_df['材料唯一码1'] == code) | (same_unit_df['材料唯一码2'] == code)].tolist()
        if len(indices) == 3:
            idx1, idx2, idx3 = (indices[0], indices[1], indices[2])
            pos1_str = df.at[idx1, '焊点位置']
            pos2_str = df.at[idx2, '焊点位置']
            pos3_str = df.at[idx3, '焊点位置']
            try:
                p1 = np.array([float(c) for c in pos1_str.split(',') if c.strip()])
                p2 = np.array([float(c) for c in pos2_str.split(',') if c.strip()])
                p3 = np.array([float(c) for c in pos3_str.split(',') if c.strip()])
                if not (p1.shape == (3,) and p2.shape == (3,) and (p3.shape == (3,)) and np.isfinite(p1).all() and np.isfinite(p2).all() and np.isfinite(p3).all()):
                    raise ValueError('无效的坐标维度')
            except (ValueError, AttributeError, IndexError):
                continue
            if np.array_equal(p1, p2) or np.array_equal(p1, p3) or np.array_equal(p2, p3):
                continue
            dist12_sq = np.sum((p1 - p2) ** 2)
            dist13_sq = np.sum((p1 - p3) ** 2)
            dist23_sq = np.sum((p2 - p3) ** 2)
            distances = {dist12_sq: idx3, dist13_sq: idx2, dist23_sq: idx1}
            max_dist_sq = max(distances.keys())
            keys_list = list(distances.keys())
            if keys_list.count(max_dist_sq) > 1:
                continue
            branch_index = distances[max_dist_sq]
            branch_row = df.loc[branch_index]
            branch_can_prefab = False
            flange_weld_index = None
            desc1_is_pipe = row_material_matches(branch_row, 1, 'pipe')
            desc2_is_pipe = row_material_matches(branch_row, 2, 'pipe')
            if desc1_is_pipe or desc2_is_pipe:
                if desc1_is_pipe:
                    pipe_quantity = branch_row['数量1']
                    pipe_code = branch_row['材料唯一码1']
                else:
                    pipe_quantity = branch_row['数量2']
                    pipe_code = branch_row['材料唯一码2']
                if pd.notna(pipe_quantity) and float(pipe_quantity) <= 0.3:
                    unit_no = branch_row['单元号']
                    same_unit_df = df[df['单元号'] == unit_no]
                    pipe_welds = same_unit_df[(same_unit_df['材料唯一码1'] == pipe_code) | (same_unit_df['材料唯一码2'] == pipe_code)]
                    if len(pipe_welds) == 2:
                        other_weld_indices = pipe_welds.index[pipe_welds.index != branch_index]
                        if len(other_weld_indices) == 1:
                            other_weld_index = other_weld_indices[0]
                            other_row = df.loc[other_weld_index]
                            other_desc1_is_pipe = row_material_matches(other_row, 1, 'pipe')
                            other_desc2_is_pipe = row_material_matches(other_row, 2, 'pipe')
                            other_desc1_is_flange = row_material_matches(other_row, 1, 'flange')
                            other_desc2_is_flange = row_material_matches(other_row, 2, 'flange')
                            if other_desc1_is_pipe and other_desc2_is_flange or (other_desc2_is_pipe and other_desc1_is_flange):
                                branch_can_prefab = True
                                flange_weld_index = other_weld_index
            if branch_can_prefab and flange_weld_index is not None:
                df.loc[branch_index, '焊点类型'] = 'S'
                df.loc[branch_index, '规则'] = 'S-F003'
                df.loc[flange_weld_index, '焊点类型'] = 'S'
                df.loc[flange_weld_index, '规则'] = 'S-F003'
            else:
                df.loc[branch_index, '焊点类型'] = 'F'
                df.loc[branch_index, '规则'] = 'S-F003'
            main_indices = [i for i in indices if i != branch_index]
            if len(main_indices) == 2:
    
                def _is_connected_whole_pipe(weld_idx, tee_code):
                    r = df.loc[weld_idx]
                    if r['材料唯一码1'] == tee_code:
                        other_desc = r['描述2']
                        other_code = r['材料唯一码2']
                        other_qty = r['数量2']
                    elif r['材料唯一码2'] == tee_code:
                        other_desc = r['描述1']
                        other_code = r['材料唯一码1']
                        other_qty = r['数量1']
                    else:
                        return (False, None)
                    if not material_matches(other_desc, other_code, 'pipe'):
                        return (False, None)
                    if pd.isna(other_qty):
                        return (False, None)
                    try:
                        q = float(other_qty)
                    except (ValueError, TypeError):
                        return (False, None)
                    if q in (6.0, 12.0):
                        return (True, q)
                    return (False, None)
                ok1, q1 = _is_connected_whole_pipe(main_indices[0], code)
                ok2, q2 = _is_connected_whole_pipe(main_indices[1], code)
                if ok1 and ok2 and (df.loc[main_indices[0], '焊点类型'] == 'S') and (df.loc[main_indices[1], '焊点类型'] == 'S'):
                    if q1 is not None and q2 is not None and (q1 != q2):
                        idx_to_F = main_indices[0] if q1 > q2 else main_indices[1]
                    else:
                        z1 = df.loc[main_indices[0], 'z']
                        z2 = df.loc[main_indices[1], 'z']
                        if pd.isna(z1) or pd.isna(z2):
                            continue
                        idx_to_F = main_indices[0] if z1 <= z2 else main_indices[1]
                    df.loc[idx_to_F, '焊点类型'] = 'F'
                    df.loc[idx_to_F, '规则'] = 'S-F003'

    context.frame = df
