"""Ported S-F018 from user source, preserving execution order."""
from ..materials import ascii_uppercase, count, pd

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    def sf018_build_context(df):
        context = {'index_codes': {}, 'index_unit': {}, 'coords': {}, 'unit_material_to_welds': {}}
        positions = df['焊点位置'].astype(str).str.split(',', expand=True)
        if positions.shape[1] >= 3:
            positions = positions.iloc[:, :3].apply(pd.to_numeric, errors='coerce')
        else:
            positions = pd.DataFrame(index=df.index, columns=[0, 1, 2], dtype=float)
        for idx in df.index:
            code1 = df.at[idx, '材料唯一码1']
            code2 = df.at[idx, '材料唯一码2']
            unit_no = df.at[idx, '单元号']
            codes = tuple((code for code in (code1, code2) if pd.notna(code)))
            context['index_codes'][idx] = codes
            context['index_unit'][idx] = unit_no
            try:
                context['coords'][idx] = (float(positions.at[idx, 0]), float(positions.at[idx, 1]), float(positions.at[idx, 2]))
            except Exception:
                context['coords'][idx] = None
            for code in codes:
                context['unit_material_to_welds'].setdefault((unit_no, code), []).append(idx)
        return context
    
    def sf018_generate_segment_labels():
        for label_number in count(1):
            result = ''
            while label_number:
                label_number, remainder = divmod(label_number - 1, 26)
                result = ascii_uppercase[remainder] + result
            yield result
    
    def sf018_find_connected_segments(group):
        segment_label_gen = sf018_generate_segment_labels()
        group = group.reset_index(drop=True)
        connected_segments = {}
        visited = set()
        code_to_rows = {}
        for row_index, row in group.iterrows():
            for code in (row['材料唯一码1'], row['材料唯一码2']):
                if pd.notna(code):
                    code_to_rows.setdefault(code, set()).add(row_index)
    
        def dfs(row_index, label):
            if row_index in visited:
                return
            visited.add(row_index)
            connected_segments[row_index] = label
            row = group.loc[row_index]
            connected_rows = set()
            for code in (row['材料唯一码1'], row['材料唯一码2']):
                if pd.notna(code):
                    connected_rows.update(code_to_rows.get(code, set()))
            for idx in connected_rows:
                dfs(idx, label)
        for index, _ in group.iterrows():
            if index not in visited:
                dfs(index, next(segment_label_gen))
        return connected_segments
    
    def sf018_label_core_segments(df):
        df_filtered = df[(df['焊点类型'] == 'S') & (df['公称直径'] > SMALL_DIAMETER_DN)].copy()
        df_filtered['管段编号'] = None
        for _, group in df_filtered.groupby('管线号'):
            connected_segments = sf018_find_connected_segments(group)
            for index, label in connected_segments.items():
                df_filtered.at[group.index[index], '管段编号'] = label
        return df_filtered
    
    def sf018_label_pipeline_segments(df, pipeline_no):
        mask = (df['焊点类型'] == 'S') & (df['公称直径'] > SMALL_DIAMETER_DN) & (df['管线号'] == pipeline_no)
        pipeline_df = df.loc[mask].copy()
        pipeline_df['管段编号'] = None
        if pipeline_df.empty:
            return pipeline_df
        connected_segments = sf018_find_connected_segments(pipeline_df)
        for index, label in connected_segments.items():
            pipeline_df.at[pipeline_df.index[index], '管段编号'] = label
        return pipeline_df
    
    def sf018_get_material_codes(context, weld_indices):
        if not weld_indices:
            return set()
        material_codes = set()
        for idx in weld_indices:
            material_codes.update(context['index_codes'].get(idx, ()))
        return material_codes
    
    def sf018_expand_segment_welds(context, unit_no, core_indices, cache):
        material_codes = sf018_get_material_codes(context, core_indices)
        if not material_codes:
            return []
        cache_key = (unit_no, frozenset(material_codes))
        cached = cache.get(cache_key)
        if cached is not None:
            return cached
        related_indices = set()
        for code in material_codes:
            related_indices.update(context['unit_material_to_welds'].get((unit_no, code), []))
        result = sorted(related_indices)
        cache[cache_key] = result
        return result
    
    def sf018_count_segment_components(context, weld_indices):
        return len(sf018_get_material_codes(context, weld_indices))
    
    def sf018_build_core_graph(context, core_indices):
        adjacency = {idx: set() for idx in core_indices}
        for i, idx_a in enumerate(core_indices):
            codes_a = set(context['index_codes'].get(idx_a, ()))
            for idx_b in core_indices[i + 1:]:
                codes_b = set(context['index_codes'].get(idx_b, ()))
                common_codes = codes_a.intersection(codes_b)
                if common_codes:
                    adjacency[idx_a].add(idx_b)
                    adjacency[idx_b].add(idx_a)
        return adjacency
    
    def sf018_order_core_segment(context, core_indices):
        if len(core_indices) <= 1:
            return list(core_indices)
        adjacency = sf018_build_core_graph(context, core_indices)
        degrees = {idx: len(neighbors) for idx, neighbors in adjacency.items()}
        branch_nodes = [idx for idx, degree in degrees.items() if degree > 2]
        if branch_nodes:
            return sorted(core_indices)
        endpoints = sorted([idx for idx, degree in degrees.items() if degree <= 1])
        start = endpoints[0] if endpoints else min(core_indices)
        ordered = []
        visited = set()
        current = start
        previous = None
        while current is not None and current not in visited:
            ordered.append(current)
            visited.add(current)
            next_candidates = sorted((idx for idx in adjacency[current] if idx != previous and idx not in visited))
            previous, current = (current, next_candidates[0] if next_candidates else None)
        if len(ordered) != len(core_indices):
            remaining = sorted((idx for idx in core_indices if idx not in visited))
            ordered.extend(remaining)
        return ordered
    
    def sf018_parse_positions(context, weld_indices):
        if not weld_indices:
            return None
        coords = [context['coords'].get(idx) for idx in weld_indices]
        coords = [coord for coord in coords if coord is not None and (not any((pd.isna(value) for value in coord)))]
        if not coords:
            return None
        xs = [coord[0] for coord in coords]
        ys = [coord[1] for coord in coords]
        zs = [coord[2] for coord in coords]
        span_x = max(xs) - min(xs)
        span_y = max(ys) - min(ys)
        span_z = max(zs) - min(zs)
        return (span_x, span_y, span_z)
    
    def sf018_is_span_valid(spans):
        if spans is None:
            return True
        ordered_spans = sorted(spans)
        return ordered_spans[-1] < 12000 and ordered_spans[-2] < 2500
    
    def sf018_span_score(spans):
        if spans is None:
            return (0.0, 0.0)
        ordered_spans = sorted((float(value) for value in spans))
        return (ordered_spans[-1], ordered_spans[-2])
    
    def sf018_find_first_break_index(context, ordered_core_indices, unit_no, expand_cache):
        if not ordered_core_indices:
            return None
        for end in (ordered_core_indices, list(reversed(ordered_core_indices))):
            prefix = []
            for core_idx in end:
                prefix.append(core_idx)
                expanded_indices = sf018_expand_segment_welds(context, unit_no, prefix, expand_cache)
                spans = sf018_parse_positions(context, expanded_indices)
                if not sf018_is_span_valid(spans):
                    return core_idx
        return None
    
    def sf018_apply_rule(df):
        seen_signatures = set()
        stalled_segments = {}
        context = sf018_build_context(df)
        expand_cache = {}
        candidate_pipelines = [pipeline_no for pipeline_no in df.loc[(df['焊点类型'] == 'S') & (df['公称直径'] > SMALL_DIAMETER_DN), '管线号'].dropna().drop_duplicates().tolist()]
        df['管段编号'] = None
        for pipeline_no in candidate_pipelines:
            while True:
                pipeline_mask = df['管线号'] == pipeline_no
                df.loc[pipeline_mask, '管段编号'] = None
                df_labeled = sf018_label_pipeline_segments(df, pipeline_no)
                if df_labeled.empty:
                    break
                df.loc[df_labeled.index, '管段编号'] = df_labeled['管段编号']
                changed = False
                for segment_number, group in df_labeled.groupby('管段编号', dropna=True):
                    if pd.isna(segment_number):
                        continue
                    core_indices = group.index.tolist()
                    if not core_indices:
                        continue
                    if len(core_indices) <= 1:
                        continue
                    unit_no = group.iloc[0]['单元号']
                    full_indices = sf018_expand_segment_welds(context, unit_no, core_indices, expand_cache)
                    if sf018_count_segment_components(context, full_indices) <= 1:
                        continue
                    segment_signature = (pipeline_no, unit_no, tuple(sorted(core_indices)), tuple(sorted(full_indices)))
                    if segment_signature in seen_signatures:
                        continue
                    spans = sf018_parse_positions(context, full_indices)
                    current_score = sf018_span_score(spans)
                    if sf018_is_span_valid(spans):
                        seen_signatures.add(segment_signature)
                        continue
                    stalled_key = (pipeline_no, unit_no, sf018_count_segment_components(context, full_indices))
                    previous_score = stalled_segments.get(stalled_key)
                    if previous_score is not None and current_score >= previous_score:
                        seen_signatures.add(segment_signature)
                        continue
                    ordered_core_indices = sf018_order_core_segment(context, core_indices)
                    break_idx = sf018_find_first_break_index(context, ordered_core_indices, unit_no, expand_cache)
                    if break_idx is None:
                        seen_signatures.add(segment_signature)
                        continue
                    if df.at[break_idx, '焊点类型'] != 'F':
                        df.at[break_idx, '焊点类型'] = 'F'
                        df.at[break_idx, '规则'] = 'S-F018'
                        stalled_segments[stalled_key] = current_score
                        changed = True
                        break
                    seen_signatures.add(segment_signature)
                if not changed:
                    break
    sf018_apply_rule(df)

    context.frame = df
