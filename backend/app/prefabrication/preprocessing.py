from .materials import *

imperial_map = {'1/8': 0.125, '1/4': 0.25, '3/8': 0.375, '1/2': 0.5, '3/4': 0.75, '11/4': 1.25, '11/2': 1.5, '21/2': 2.5, '31/2': 3.5}

def convert_imperial(value):
    """将英制分数值转换为小数"""
    str_val = str(value).strip().replace(' ', '')
    if str_val in imperial_map:
        return imperial_map[str_val]
    try:
        return float(str_val)
    except (ValueError, TypeError):
        return np.nan

def determine_direction(df_pipeline):
    """
    按“共享材料唯一码 + 元件拓扑”确定焊口走向。

    - 同一根直管的两端焊口共享材料唯一码，以两端焊口坐标向量作为高置信度方向；
    - 弯头、三通、支管台和管帽属于变向/分支/终止元件，绝不使用其端口连线判向；
    - 异径管、法兰、阀门和仪表等双端直通元件可作为无直管时的低一级方向来源；
    - 保留XY平面内整体45°安装管线的xy_pos和xy_neg方向；
    - 无可靠拓扑方向来源时保持空值，不再按焊点编号相邻关系强行推测。
    """
    if df_pipeline.empty:
        return pd.Series(dtype=object)

    def classify_direction(point1, point2):
        """按与标准轴向的夹角分类，方向不区分正反。"""
        vector = np.asarray(point2, dtype=float) - np.asarray(point1, dtype=float)
        if not np.isfinite(vector).all():
            return None
        length = float(np.linalg.norm(vector))
        if length <= DIRECTION_MIN_SEGMENT_LENGTH:
            return None
        unit_vector = vector / length
        sqrt_half = np.sqrt(0.5)
        standard_directions = {'x': np.array([1.0, 0.0, 0.0]), 'y': np.array([0.0, 1.0, 0.0]), 'z': np.array([0.0, 0.0, 1.0]), 'xy_pos': np.array([sqrt_half, sqrt_half, 0.0]), 'xy_neg': np.array([sqrt_half, -sqrt_half, 0.0])}
        best_direction = None
        best_angle = float('inf')
        for direction_name, standard_vector in standard_directions.items():
            cosine = float(np.clip(abs(np.dot(unit_vector, standard_vector)), 0.0, 1.0))
            angle = float(np.degrees(np.arccos(cosine)))
            if angle < best_angle:
                best_direction = direction_name
                best_angle = angle
        if best_angle <= DIRECTION_MAX_ANGLE_DEG:
            return best_direction
        return None

    def normalize_component_code(value):
        if pd.isna(value):
            return None
        code = str(value).strip()
        if not code or code.lower() == 'nan':
            return None
        return code
    component_occurrences = defaultdict(list)
    for row_index, row in df_pipeline.iterrows():
        unit_no = row.get('单元号')
        unit_key = '' if pd.isna(unit_no) else str(unit_no).strip()
        for side in (1, 2):
            component_code = normalize_component_code(row.get(f'材料唯一码{side}'))
            if component_code is None:
                continue
            component_occurrences[unit_key, component_code].append({'index': row_index, 'description': row.get(f'描述{side}'), 'material_code': component_code})
    direction_state = {}
    ambiguous_indices = set()

    def assign_direction(row_index, direction, confidence, source_key):
        if direction is None or row_index in ambiguous_indices:
            return
        current = direction_state.get(row_index)
        if current is None or confidence > current[1]:
            direction_state[row_index] = (direction, confidence, source_key)
        elif confidence == current[1] and direction != current[0]:
            direction_state.pop(row_index, None)
            ambiguous_indices.add(row_index)
    inline_component_confidence = {'pipe': 300, 'reducer': 220, 'flange': 200, 'valve': 180, 'instrument': 180}
    direction_changing_components = {'elbow', 'tee', 'branch_outlet', 'cap'}
    for component_key, occurrences in component_occurrences.items():
        unique_occurrences = {}
        component_values = []
        for occurrence in occurrences:
            unique_occurrences.setdefault(occurrence['index'], occurrence)
            component_values.append((occurrence['description'], occurrence['material_code']))
        component_types = [classify_component(description, material_code) for description, material_code in component_values]
        component_type = next((item for item in component_types if item != 'other'), 'other')
        if component_type in direction_changing_components:
            continue
        if component_type not in inline_component_confidence:
            continue
        row_indices = list(unique_occurrences)
        if len(row_indices) > 2 and component_type == 'pipe':
            farthest_pair = None
            farthest_distance = -1.0
            for first_pos in range(len(row_indices) - 1):
                for second_pos in range(first_pos + 1, len(row_indices)):
                    first_index = row_indices[first_pos]
                    second_index = row_indices[second_pos]
                    first_point = df_pipeline.loc[first_index, ['x', 'y', 'z']].to_numpy(dtype=float)
                    second_point = df_pipeline.loc[second_index, ['x', 'y', 'z']].to_numpy(dtype=float)
                    if not np.isfinite(first_point).all() or not np.isfinite(second_point).all():
                        continue
                    distance = float(np.linalg.norm(second_point - first_point))
                    if distance > farthest_distance:
                        farthest_distance = distance
                        farthest_pair = (first_index, second_index, first_point, second_point)
            if farthest_pair is not None:
                first_index, second_index, first_point, second_point = farthest_pair
                direction = classify_direction(first_point, second_point)
                for row_index in (first_index, second_index):
                    assign_direction(row_index, direction, 260, component_key)
            continue
        if len(row_indices) != 2:
            continue
        point1 = df_pipeline.loc[row_indices[0], ['x', 'y', 'z']].to_numpy(dtype=float)
        point2 = df_pipeline.loc[row_indices[1], ['x', 'y', 'z']].to_numpy(dtype=float)
        direction = classify_direction(point1, point2)
        confidence = inline_component_confidence[component_type]
        for row_index in row_indices:
            assign_direction(row_index, direction, confidence, component_key)
    directions = pd.Series(index=df_pipeline.index, dtype=object)
    for row_index, (direction, _, _) in direction_state.items():
        directions.loc[row_index] = direction
    return directions

COLUMNS = ['管线号', '页码', '焊点编号', '管段编号', '公称直径', '焊点外径', '英制', '吋径', '壁厚系列1', '壁厚系列2', '材质1', '材质2', '焊点类型', '焊接类型', '管路等级', '热处理', '管道级别', '焊接材料1', '描述1', '数量1', '单位1', '材料唯一码1', '元件1坐标', '焊接材料2', '描述2', '数量2', '单位2', '材料唯一码2', '元件2坐标', '焊点位置', '焊点坐标(焊缝两侧管子坐标)', '焊口位置信息标识符', '单元号']
