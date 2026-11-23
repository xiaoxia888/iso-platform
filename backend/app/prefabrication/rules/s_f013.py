"""Ported S-F013 from user source, preserving execution order."""
from ..materials import ascii_uppercase, count, np, pd

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    def generate_segment_labels():
        for label_number in count(1):
            result = ''
            while label_number:
                label_number, remainder = divmod(label_number - 1, 26)
                result = ascii_uppercase[remainder] + result
            yield result
    
    def find_connected_segments_advanced(group):
        segment_label_gen = generate_segment_labels()
        group = group.reset_index(drop=True)
        connected_segments = {}
        visited = set()
    
        def dfs(row_index, label):
            if row_index in visited:
                return
            visited.add(row_index)
            connected_segments[row_index] = label
            row = group.loc[row_index]
            connected_rows = group[(group['材料唯一码1'] == row['材料唯一码1']) | (group['材料唯一码1'] == row['材料唯一码2']) | (group['材料唯一码2'] == row['材料唯一码1']) | (group['材料唯一码2'] == row['材料唯一码2'])].index
            for idx in connected_rows:
                dfs(idx, label)
        for index, _ in group.iterrows():
            if index not in visited:
                label = next(segment_label_gen)
                dfs(index, label)
        return connected_segments
    
    def find_and_label_connected_segments(df):
        df_filtered = df[df['焊点类型'] == 'S'].copy()
        df_filtered['管段编号'] = None
        for pipeline, group in df_filtered.groupby('管线号'):
            connected_segments = find_connected_segments_advanced(group)
            for index, label in connected_segments.items():
                df_filtered.at[group.index[index], '管段编号'] = label
        return df_filtered
    df_labeled = find_and_label_connected_segments(df)
    df_labeled
    df['管段编号'] = df_labeled['管段编号']
    diameter_condition = df['公称直径'] > SMALL_DIAMETER_DN
    filtered_df = df[diameter_condition]
    for (pipeline_no, segment_no), group in filtered_df.groupby(['管线号', '管段编号']):
        unique_material_codes = pd.unique(group[['材料唯一码1', '材料唯一码2']].values.ravel('K'))
        filtered_group = group[group['材料唯一码1'].isin(unique_material_codes) | group['材料唯一码2'].isin(unique_material_codes)]
        counter = 0
        positions = []
        s_indices = []
        for index, row in filtered_group.iterrows():
            if row['焊点类型'] == 'S':
                current_position = row[['x', 'y', 'z']].to_numpy(dtype=np.float64)
                if not np.isfinite(current_position).all():
                    counter = 0
                    positions = []
                    s_indices = []
                    continue
                counter += 1
                positions.append(current_position)
                s_indices.append(index)
                if counter >= 3:
                    xs, ys, zs = zip(*positions)
                    if not (len(set(xs)) == 1 or len(set(ys)) == 1 or len(set(zs)) == 1):
                        update_index = s_indices[-2]
                        df.at[update_index, '焊点类型'] = 'F'
                        df.at[update_index, '规则'] = 'S-F013'
                        counter = 1
                        positions = [current_position]
                        s_indices = [index]
            else:
                counter = 0
                positions = []
                s_indices = []

    context.frame = df
