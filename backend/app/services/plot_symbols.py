"""Recognize native weld glyphs, independently from IDF object matching."""
import math

from app.domain.geometry import interpolate, point_key, subtract


def cross(a, b):
    return a[0]*b[1]-a[1]*b[0]


def plate_faces(plot, *, capture_paths=False):
    """Find thin native flange plates and the centre of each axial face."""
    result = []
    for path in plot.paths:
        if not 5 <= len(path) <= 9 or math.dist(path[0], path[-1]) > .12:
            continue
        points = list(dict.fromkeys(path[:-1]))
        while len(points) > 4:
            for i, point in enumerate(points):
                a = subtract(point, points[i-1])
                b = subtract(points[(i+1) % len(points)], point)
                if abs(cross(a, b)) <= .13*max(math.hypot(*a), math.hypot(*b)) and sum(x*y for x, y in zip(a, b)) > 0:
                    points.pop(i)
                    break
            else:
                break
        if len(points) != 4:
            continue
        edges = [subtract(points[(i+1) % 4], point) for i, point in enumerate(points)]
        lengths = [math.hypot(*edge) for edge in edges]
        if min(lengths) < .15:
            continue
        if any(abs(cross(edges[i], edges[i+2]))/(lengths[i]*lengths[i+2]) > .13 for i in (0, 1)):
            continue
        long_edge = 0 if lengths[0] > lengths[1] else 1
        major = (lengths[long_edge]+lengths[long_edge+2])/2
        minor = (lengths[1-long_edge]+lengths[3-long_edge])/2
        if not 1.5 <= major <= 16 or not .15 <= minor <= 2.2 or major/minor < 2.5:
            continue
        faces = [interpolate(points[i], points[(i+1) % 4], .5) for i in (long_edge, long_edge+2)]
        axis = subtract(faces[1], faces[0])
        length = math.hypot(*axis)
        if length >= .15:
            plate = {'faces': faces, 'axis': tuple(v/length for v in axis)}
            if capture_paths:
                plate['path'] = path
            result.append(plate)
    return result


def native_weld_symbols(plot, *, capture_paths=False):
    results = {}
    for index, path in enumerate(plot.paths):
        for begin in range(max(0, len(path)-13)):
            points = path[begin:begin+14]
            if points[0] != points[-1] or len(set(points)) != 7:
                continue
            width = max(p[0] for p in points)-min(p[0] for p in points)
            height = max(p[1] for p in points)-min(p[1] for p in points)
            if 0.4 < width < 3.5 and 0.4 < height < 3.5:
                symbol = {'point': points[0], 'kind': 'native-butt-symbol'}
                if capture_paths:
                    symbol['paths'] = [points]
                results[point_key(points[0])] = symbol
        # Some writers start the hatch before lifting the pen after the outline.
        outline = path[:7]
        if len(outline) == 7 and outline[0] == outline[-1] and len(set(outline)) == 6:
            xs, ys = zip(*outline)
            left, right, bottom, top = min(xs), max(xs), min(ys), max(ys)
            if 0.4 < right-left < 3.5 and 0.4 < top-bottom < 3.5:
                fills = [other for other in plot.paths[index+1:index+25]
                         if len(other) >= 2 and all(left-.1 <= x <= right+.1 and bottom-.1 <= y <= top+.1 for x, y in other)
                         and abs(other[0][1]-other[-1][1]) < .12]
                if len(fills) >= 4:
                    center = ((left+right)/2, (bottom+top)/2)
                    symbol = {'point': center, 'kind': 'native-filled-butt-symbol',
                              'bounds': (left, bottom, right, top)}
                    if capture_paths:
                        pen = list(outline)
                        for x, y in path[7:]:
                            if not (left-.1 <= x <= right+.1 and bottom-.1 <= y <= top+.1):
                                break
                            pen.append((x, y))
                        symbol['paths'] = [pen, *fills]
                    results[point_key(center)] = symbol
        for begin in range(max(0, len(path)-5)):
            points = path[begin:begin+6]
            if points[0] != points[-1] or len(set(points)) != 5 or index+1 >= len(plot.paths):
                continue
            middle = interpolate(points[1], points[4], .5)
            hatch = plot.paths[index+1]
            width = max(p[0] for p in points)-min(p[0] for p in points)
            height = max(p[1] for p in points)-min(p[1] for p in points)
            if (math.dist(middle, points[0]) < .12 and .4 < width < 5.5 and .4 < height < 5.5
                    and len(hatch) >= 18 and math.dist(hatch[0], points[1]) < .15
                    and math.dist(hatch[17], points[2]) < .15):
                results[point_key(points[0])] = {'point': points[0], 'kind': 'native-socket-symbol'}
    for symbol in dashed_socket_symbols(plot):
        results.setdefault(point_key(symbol['point']),symbol)
    return list(results.values())


def dashed_socket_symbols(plot):
    """PDMS can emit the outline and hatch as separate dashed pen strokes.

    Require a small closed outline in emission order and dense internal hatch;
    a dimension arrow or an isolated pipe endpoint is not a weld glyph.
    """
    for index,path in enumerate(plot.paths):
        if not 2<=len(path)<=3 or math.dist(path[0],path[-1])<.15: continue
        contour=list(path)
        for last in range(index+1,min(index+25,len(plot.paths))):
            following=plot.paths[last]
            if not 2<=len(following)<=3 or math.dist(contour[-1],following[0])>.55: break
            contour.extend(following)
            if math.dist(contour[0],contour[-1])>.15: continue
            if last-index<6: break
            xs,ys=[p[0] for p in contour],[p[1] for p in contour]
            left,right,bottom,top=min(xs),max(xs),min(ys),max(ys)
            if not (.5<right-left<5.5 and .5<top-bottom<5.5): break
            hatch=[p for p in plot.paths[last+1:last+46] if 2<=len(p)<=3 and
                   all(left-.16<=x<=right+.16 and bottom-.16<=y<=top+.16 for x,y in p)]
            if len(hatch)>=20:
                yield {'point':contour[0],'kind':'native-socket-symbol-dashed'}
            break


def dashed_butt_paths(plot, center):
    """Check short, consecutive pen dashes around a proven pipe endpoint."""
    def local(path):
        return 2 <= len(path) <= 3 and all(math.dist(point, center) <= 1.8 for point in path)

    for index, path in enumerate(plot.paths):
        if not local(path):
            continue
        contour = list(path)
        for end, following in enumerate(plot.paths[index+1:index+13], index+1):
            if not local(following) or not .12 <= math.dist(contour[-1], following[0]) <= .5:
                break
            contour.extend(following)
            if len(contour) < 12 or math.dist(contour[0], contour[-1]) > .15:
                continue
            xs, ys = zip(*contour)
            width, height = max(xs)-min(xs), max(ys)-min(ys)
            middle = (min(xs)+width/2, min(ys)+height/2)
            if .8 <= width <= 3.5 and .8 <= height <= 3.5 and math.dist(middle, center) <= .16:
                return plot.paths[index:end+1]
            break
    return []


def has_dashed_butt_outline(plot, center):
    return bool(dashed_butt_paths(plot, center))

