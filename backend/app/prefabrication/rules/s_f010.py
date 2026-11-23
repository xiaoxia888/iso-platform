"""Ported S-F010 from user source, preserving execution order."""
def apply(context):
    df = context.frame
    df2 = context.equipment

    try:
        filtered_df2 = df2
        法兰_coordinates = filtered_df2['设备法兰口坐标'].tolist()
        备注_list = filtered_df2['备注'].tolist() if '备注' in filtered_df2.columns else [None] * len(法兰_coordinates)
    
        def parse_and_round_coordinates(coord_str):
            try:
                coords = coord_str.strip('()').split(',')
                if len(coords) == 3:
                    rounded_coords = [round(float(c.strip())) for c in coords]
                    return tuple(rounded_coords)
                return None
            except:
                return None
        rounded_法兰_coordinates = []
        coord_to_备注 = {}
        for coord, 备注 in zip(法兰_coordinates, 备注_list):
            rounded_coord = parse_and_round_coordinates(coord)
            if rounded_coord:
                rounded_法兰_coordinates.append(rounded_coord)
                coord_to_备注[rounded_coord] = 备注
        for index, row in df.iterrows():
            rounded_weld_position = parse_and_round_coordinates(row['焊点位置'])
            if rounded_weld_position and rounded_weld_position in rounded_法兰_coordinates:
                当前备注 = coord_to_备注.get(rounded_weld_position, None)
                df.at[index, '焊点类型'] = 'F'
                df.at[index, '规则'] = 'S-F010'
    except Exception as e:
        pass

    context.frame = df
    context.shared['parse_coordinates'] = parse_and_round_coordinates
    context.shared['equipment_coordinates'] = rounded_法兰_coordinates
