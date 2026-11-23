"""Ported S-F024 from user source, preserving execution order."""
from ..materials import defaultdict, np, pd

def apply(context):
    df = context.frame

    jacket_report_data = []
    df['管线号'] = df['管线号'].astype(str).str.strip()
    all_pipe_nos = df['管线号'].unique()
    pipe_map = defaultdict(lambda: {'inner': None, 'outer': None})
    for pipe_no in all_pipe_nos:
        base_name = pipe_no.replace('(OUT)', '').strip()
        if '(OUT)' in pipe_no:
            pipe_map[base_name]['outer'] = pipe_no
        else:
            pipe_map[base_name]['inner'] = pipe_no
    jacket_pairs = []
    for base_name, names in pipe_map.items():
        if names['inner'] and names['outer']:
            jacket_pairs.append({'inner': names['inner'], 'outer': names['outer']})
    if jacket_pairs:
        for pair in jacket_pairs:
            inner_pipe_no = pair['inner']
            outer_pipe_no = pair['outer']
            inner_welds = df[df['管线号'] == inner_pipe_no]
            outer_welds = df[df['管线号'] == outer_pipe_no]
            if inner_welds.empty or outer_welds.empty:
                continue
            outer_welds = outer_welds.dropna(subset=['x', 'y', 'z'])
            inner_welds = inner_welds.dropna(subset=['x', 'y', 'z'])
            if inner_welds.empty or outer_welds.empty:
                continue
            outer_weld_coords = outer_welds[['x', 'y', 'z']].to_numpy(dtype=np.float64)
            outer_weld_indices = outer_welds.index.to_numpy()
            for inner_idx, inner_weld in inner_welds.iterrows():
                inner_weld_pos = inner_weld[['x', 'y', 'z']].to_numpy(dtype=np.float64)
                distances = np.linalg.norm(outer_weld_coords - inner_weld_pos, axis=1)
                if len(distances) == 0:
                    continue
                min_dist_idx = np.argmin(distances)
                min_dist = distances[min_dist_idx]
                if min_dist <= 130:
                    closest_outer_weld_idx = outer_weld_indices[min_dist_idx]
                    inner_weld_type = df.loc[inner_idx, '焊点类型']
                    df.loc[closest_outer_weld_idx, '焊点类型'] = inner_weld_type
                    df.loc[closest_outer_weld_idx, '规则'] = 'S-F024'
                    jacket_report_data.append({'夹套内管': inner_pipe_no, '对应的夹套外管': outer_pipe_no, '内管焊口号': df.loc[inner_idx, '焊点编号'], '对应的外管焊口号': df.loc[closest_outer_weld_idx, '焊点编号'], '焊点类型': inner_weld_type})
    if jacket_report_data:
        report_df = pd.DataFrame(jacket_report_data)
        report_df.rename(columns={'夹套内管': '夹套内管', '对应的夹套外管': '对应的夹套外管', '内管焊口号': '内管焊口号', '对应的外管焊口号': '对应的外管焊口号', '焊点类型': '焊点类型'}, inplace=True)

    context.frame = df
