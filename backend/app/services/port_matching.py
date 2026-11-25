"""Local native symbol evidence for short single-ended port forms."""
import math
from collections import defaultdict
from app.domain.geometry import point_key


def compatible_symbol(symbol,kind):
    if kind=='bw': return 'butt-symbol' in symbol['kind']
    if kind in {'sw','tap'}: return 'socket-symbol' in symbol['kind']
    return True


def local_port_candidate(component,weld,anchor,symbols,component_welds):
    # Native eccentric-reducer offsets and FLSW sockets are schematic. The
    # projected 3D centroid need not point towards the actual connection.
    if component.kind=='flange' and component.skey in {'FLWN','FLSW','FLSO'}:
        radius=2.2
    elif component.kind=='reducer':
        radius=6.0
    else: return None
    relevant=[row for row in component_welds if row['source']!='split' and row['kind']==weld['kind']]
    if len(relevant)!=1: return None
    candidates=[symbol for symbol in symbols if compatible_symbol(symbol,weld['kind']) and
                math.dist(symbol['point'],anchor)<=radius]
    return candidates[0] if len(candidates)==1 else None


def reject_shared_points(welds):
    grouped=defaultdict(list)
    for row in welds:
        if (location:=row.get('location')):
            grouped[(location['page'],*point_key((location['x_mm'],location['y_mm']),2))].append(row)
    for rows in grouped.values():
        if len(rows)<2:continue
        def authority(row):
            if row.get('location_status')=='manual':return 0
            if row['location'].get('method') in {'native-weld-point-HIT','explicit-IDF-weld-HIT'}:return 1
            if row['location'].get('method') in {
                'native-valve-port-outline-HIT', 'native-socket-flange-port',
                'native-threaded-fitting-port', 'native-socket-terminal-port',
            }:return 2
            return 3
        rank=min(authority(row) for row in rows)
        best=[row for row in rows if authority(row)==rank]
        consistent=all(math.dist(a['xyz_mm'],b['xyz_mm'])<=.15 for a in best for b in best)
        for row in rows:
            if row.get('location_status')=='manual':continue
            if (consistent or rank==0) and any(math.dist(row['xyz_mm'],other['xyz_mm'])<=.15 for other in best):continue
            location=row['location']
            if location not in row.get('location_candidates',[]):row.setdefault('location_candidates',[]).append(location)
            row['location'],row['location_status']=None,'ambiguous'
            note='不同三维接口映射到同一纸面点，请复核接口归属或人工定位。'
            if note not in row['review_notes']:row['review_notes'].append(note)
