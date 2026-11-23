"""Ported S-F031 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches, np, pd, re

def apply(context):
    df = context.frame
    df_device_conn = context.connections

    def extract_weld_id_num_for_sf031(weld_id):
        try:
            if pd.notna(weld_id):
                match = re.search('[0-9]+', str(weld_id))
                if match:
                    return int(match.group(0))
        except (ValueError, TypeError):
            pass
        return np.nan
    
    def is_pipe_parallel_and_between(pipe_coords, device_coords1, device_coords2, tolerance=50):
        p1 = np.array(pipe_coords[0])
        p2 = np.array(pipe_coords[1])
        d1 = np.array(device_coords1)
        d2 = np.array(device_coords2)
        pipe_vector = p2 - p1
        device_vector = d2 - d1
        if np.linalg.norm(pipe_vector) == 0 or np.linalg.norm(device_vector) == 0:
            return (False, False)
        cos_angle = np.abs(np.dot(pipe_vector, device_vector) / (np.linalg.norm(pipe_vector) * np.linalg.norm(device_vector)))
        is_parallel = cos_angle > 0.95
        if not is_parallel:
            return (False, False)
        device_unit = device_vector / np.linalg.norm(device_vector)
        v1 = p1 - d1
        v2 = p2 - d1
        proj1 = np.dot(v1, device_unit)
        proj2 = np.dot(v2, device_unit)
        device_length = np.linalg.norm(device_vector)
        min_proj = min(proj1, proj2)
        max_proj = max(proj1, proj2)
        is_between = min_proj >= -tolerance and max_proj <= device_length + tolerance
        perp_dist1 = np.linalg.norm(v1 - proj1 * device_unit)
        perp_dist2 = np.linalg.norm(v2 - proj2 * device_unit)
        is_rectangular = is_between and abs(perp_dist1 - perp_dist2) <= tolerance
        return (is_parallel, is_rectangular)
    if df_device_conn is not None and isinstance(df_device_conn, pd.DataFrame) and ('管线号' in df_device_conn.columns) and ('设备位号' in df_device_conn.columns):
        conn_df = df_device_conn[['管线号', '设备位号']].dropna(subset=['管线号', '设备位号']).copy()
        has_coords = False
        if '设备法兰口坐标' in df_device_conn.columns:
            conn_df['设备法兰口坐标'] = df_device_conn.loc[conn_df.index, '设备法兰口坐标']
            has_coords = True
        conn_df['管线号'] = conn_df['管线号'].astype(str).str.strip()
        conn_df['设备位号'] = conn_df['设备位号'].astype(str).str.strip()
        multi_pairs = conn_df.groupby(['管线号', '设备位号']).size()
        target_pairs = multi_pairs[multi_pairs >= 2]
        special_pipes = {}
        if has_coords:
            for (pipe_no, device_no), cnt in target_pairs.items():
                device_rows = conn_df[(conn_df['管线号'] == pipe_no) & (conn_df['设备位号'] == device_no)]
                coords = []
                for _, row in device_rows.iterrows():
                    coord_str = row.get('设备法兰口坐标')
                    if pd.notna(coord_str):
                        try:
                            coord = [float(c.strip()) for c in coord_str.strip('()').split(',')]
                            if len(coord) == 3 and np.isfinite(coord).all():
                                coords.append(tuple(coord))
                        except:
                            continue
                if len(coords) >= 2:
                    if pipe_no not in special_pipes:
                        special_pipes[pipe_no] = []
                    special_pipes[pipe_no].append((device_no, coords[0], coords[1]))
        target_pipe_nos = set(target_pairs.index.get_level_values(0).unique())
        if target_pipe_nos:
            df_pipe_no_norm = df['管线号'].astype(str).str.strip()
            for pipe_no in target_pipe_nos:
                pipe_mask = df_pipe_no_norm == pipe_no
                if not pipe_mask.any():
                    continue
                pipeline_df = df.loc[pipe_mask].copy()
                pipe_desc_mask1 = dataframe_side_material_matches(pipeline_df, 1, 'pipe')
                pipe_desc_mask2 = dataframe_side_material_matches(pipeline_df, 2, 'pipe')
                pipe_codes = set(pipeline_df.loc[pipe_desc_mask1, '材料唯一码1'].dropna()).union(set(pipeline_df.loc[pipe_desc_mask2, '材料唯一码2'].dropna()))
                if not pipe_codes:
                    continue
                pipe_special_info = special_pipes.get(pipe_no, [])
                for pipe_code in pipe_codes:
                    matched = pipeline_df[(pipeline_df['材料唯一码1'] == pipe_code) | (pipeline_df['材料唯一码2'] == pipe_code)]
                    if matched.empty:
                        continue
                    if len(matched) == 2 and 'x' in matched.columns and ('y' in matched.columns) and ('z' in matched.columns):
                        idx1, idx2 = (matched.index[0], matched.index[1])
                        pipe_coords_array = matched.loc[[idx1, idx2], ['x', 'y', 'z']].to_numpy(dtype=np.float64)
                        if np.isfinite(pipe_coords_array).all():
                            pipe_coords = [tuple(pipe_coords_array[0]), tuple(pipe_coords_array[1])]
                        else:
                            pipe_coords = None
                    else:
                        pipe_coords = None
    
                    def _choose_idx_to_break(df_two_rows):
                        nums = df_two_rows['焊点编号'].apply(extract_weld_id_num_for_sf031)
                        if nums.notna().any():
                            return nums.idxmin()
                        if 'z' in df_two_rows.columns and df_two_rows['z'].notna().any():
                            return df_two_rows['z'].idxmin()
                        return df_two_rows.index[0]
                    special_handled = False
                    if pipe_special_info and pipe_coords:
                        for device_no, d1, d2 in pipe_special_info:
                            is_parallel, is_rectangular = is_pipe_parallel_and_between(pipe_coords, d1, d2)
                            if is_rectangular:
                                special_handled = True
                                if len(matched) == 2 and matched['焊点类型'].eq('S').all():
                                    idx_to_F = _choose_idx_to_break(matched)
                                    df.loc[idx_to_F, '焊点类型'] = 'F'
                                    df.loc[idx_to_F, '规则'] = 'S-F031'
                                break
                    if not special_handled:
                        if len(matched) == 2:
                            if matched['焊点类型'].eq('S').all():
                                idx_to_F = _choose_idx_to_break(matched)
                                df.loc[idx_to_F, '焊点类型'] = 'F'
                                df.loc[idx_to_F, '规则'] = 'S-F031'
                        elif len(matched) > 2:
                            max_dn = matched['公称直径'].max()
                            max_rows = matched[matched['公称直径'] == max_dn]
                            if len(max_rows) == 2 and max_rows['焊点类型'].eq('S').all():
                                idx_to_F = _choose_idx_to_break(max_rows)
                                df.loc[idx_to_F, '焊点类型'] = 'F'
                                df.loc[idx_to_F, '规则'] = 'S-F031'

    context.frame = df
