"""Ported S-F010-2 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches, np, pd, re

def apply(context):
    df = context.frame

    def extract_weld_id_num_for_sf010_2(weld_id):
        try:
            if pd.notna(weld_id):
                match = re.search('[0-9]+', str(weld_id))
                if match:
                    return int(match.group(0))
        except (ValueError, TypeError):
            pass
        return np.nan
    flange_mask = dataframe_side_material_matches(df, 1, 'flange') | dataframe_side_material_matches(df, 2, 'flange')
    flange_mask &= df['规则'] != 'S-F010'
    df_flange = df.loc[flange_mask, ['管线号', '焊点编号']].copy()
    df_flange['焊点编号_数值'] = df_flange['焊点编号'].apply(extract_weld_id_num_for_sf010_2)
    df_flange = df_flange.dropna(subset=['焊点编号_数值'])
    df_flange['焊点编号_数值'] = df_flange['焊点编号_数值'].astype(int)
    if not df_flange.empty:
        for pipe_no, g in df_flange.groupby('管线号'):
            g_sorted = g.sort_values('焊点编号_数值')
            nums = g_sorted['焊点编号_数值'].to_numpy()
            idxs = g_sorted.index.to_numpy()
            if len(nums) < 4:
                continue
            breaks = np.where(np.diff(nums) != 1)[0] + 1
            segments = np.split(idxs, breaks)
            seg_nums = np.split(nums, breaks)
            for seg_idxs, seg_n in zip(segments, seg_nums):
                if len(seg_idxs) >= 4:
                    first_idx = seg_idxs[0]
                    last_idx = seg_idxs[-1]
                    middle_idxs = seg_idxs[1:-1]
                    df.loc[first_idx, '焊点类型'] = 'F'
                    df.loc[first_idx, '规则'] = 'S-F010-2'
                    df.loc[last_idx, '焊点类型'] = 'F'
                    df.loc[last_idx, '规则'] = 'S-F010-2'
                    if len(middle_idxs) > 0:
                        df.loc[middle_idxs, '焊点类型'] = 'S'
                        df.loc[middle_idxs, '规则'] = 'S-F010-2'

    context.frame = df
