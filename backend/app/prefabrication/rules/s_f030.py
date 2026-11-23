"""Ported S-F030 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches, np, pd

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    df_tees_026 = df[df['公称直径'] > SMALL_DIAMETER_DN].copy()
    mask1_026 = dataframe_side_material_matches(df_tees_026, 1, 'tee')
    mask2_026 = dataframe_side_material_matches(df_tees_026, 2, 'tee')
    codes1_026 = df_tees_026.loc[mask1_026, '材料唯一码1']
    codes2_026 = df_tees_026.loc[mask2_026, '材料唯一码2']
    unique_tee_codes_026 = pd.unique(pd.concat([codes1_026, codes2_026]).dropna())
    TOL = 50.0
    for tee_code in unique_tee_codes_026:
        code_rows = df[(df['材料唯一码1'] == tee_code) | (df['材料唯一码2'] == tee_code)]
        if code_rows.empty:
            continue
        unit_no = code_rows.iloc[0]['单元号']
        same_unit_df = df[df['单元号'] == unit_no]
        indices = same_unit_df.index[(same_unit_df['材料唯一码1'] == tee_code) | (same_unit_df['材料唯一码2'] == tee_code)].tolist()
        if len(indices) != 3:
            continue
        idx1, idx2, idx3 = (indices[0], indices[1], indices[2])
        try:
            p1 = df.loc[idx1, ['x', 'y', 'z']].to_numpy(dtype=np.float64)
            p2 = df.loc[idx2, ['x', 'y', 'z']].to_numpy(dtype=np.float64)
            p3 = df.loc[idx3, ['x', 'y', 'z']].to_numpy(dtype=np.float64)
            if not (p1.shape == (3,) and p2.shape == (3,) and (p3.shape == (3,)) and np.isfinite(p1).all() and np.isfinite(p2).all() and np.isfinite(p3).all()):
                continue
        except Exception:
            continue
        if np.allclose(p1, p2) or np.allclose(p1, p3) or np.allclose(p2, p3):
            continue
        dist12_sq = np.sum((p1 - p2) ** 2)
        dist13_sq = np.sum((p1 - p3) ** 2)
        dist23_sq = np.sum((p2 - p3) ** 2)
        distances = {dist12_sq: idx3, dist13_sq: idx2, dist23_sq: idx1}
        max_dist_sq = max(distances.keys())
        if list(distances.keys()).count(max_dist_sq) > 1:
            continue
        branch_index = distances[max_dist_sq]
        main_indices = [i for i in indices if i != branch_index]
        if len(main_indices) != 2:
            continue
        p_main1 = df.loc[main_indices[0], ['x', 'y', 'z']].to_numpy(dtype=np.float64)
        p_main2 = df.loc[main_indices[1], ['x', 'y', 'z']].to_numpy(dtype=np.float64)
        p_branch = df.loc[branch_index, ['x', 'y', 'z']].to_numpy(dtype=np.float64)
        if abs(p_main1[0] - p_main2[0]) > TOL or abs(p_main1[1] - p_main2[1]) > TOL:
            continue
        if abs(p_main1[2] - p_main2[2]) <= TOL:
            continue
        zmin = min(p_main1[2], p_main2[2])
        zmax = max(p_main1[2], p_main2[2])
        if not zmin - TOL <= p_branch[2] <= zmax + TOL:
            continue
        x0 = (p_main1[0] + p_main2[0]) / 2.0
        y0 = (p_main1[1] + p_main2[1]) / 2.0
        foot = np.array([x0, y0, p_branch[2]], dtype=np.float64)
        v = p_branch - foot
        dx, dy, dz = (abs(v[0]), abs(v[1]), abs(v[2]))
        if dz > TOL:
            continue
        if not (dx > TOL and dy > TOL):
            continue
        df.loc[main_indices, '焊点类型'] = 'F'
        df.loc[main_indices, '规则'] = 'S-F030'

    context.frame = df
