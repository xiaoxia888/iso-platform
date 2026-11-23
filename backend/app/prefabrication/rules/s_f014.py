"""Ported S-F014 from user source, preserving execution order."""
from ..materials import ascii_uppercase, count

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
    unique_combinations = df[['管线号', '管段编号']].drop_duplicates()
    for _, row in unique_combinations.iterrows():
        pipeline_number = row['管线号']
        segment_number = row['管段编号']
        filtered_df = df[(df['管线号'] == pipeline_number) & (df['管段编号'] == segment_number) & (df['公称直径'] > SMALL_DIAMETER_DN)]
        current_total = 0
        s_count = 0
        recorded_codes = set()
        for sub_index, sub_row in filtered_df.iterrows():
            code1 = sub_row['材料唯一码1']
            unit1 = sub_row['单位1']
            diameter1 = sub_row['公称直径']
            quantity1 = sub_row['数量1']
            code2 = sub_row['材料唯一码2']
            unit2 = sub_row['单位2']
            diameter2 = sub_row['公称直径']
            quantity2 = sub_row['数量2']
            if code1 not in recorded_codes:
                if unit1 == '个':
                    current_total += diameter1 * 0.005
                else:
                    current_total += quantity1
                recorded_codes.add(code1)
            if code2 not in recorded_codes:
                if unit2 == '个':
                    current_total += diameter2 * 0.005
                else:
                    current_total += quantity2
                recorded_codes.add(code2)
            if sub_row['焊点类型'] == 'S':
                s_count += 1
            else:
                s_count = 0
                current_total = 0
                recorded_codes = set()
            if s_count >= 2 and current_total > 15:
                df.at[sub_index, '焊点类型'] = 'F'
                df.at[sub_index, '规则'] = 'S-F014'
                current_total = 0
                s_count = 0
                recorded_codes = set()

    context.frame = df
