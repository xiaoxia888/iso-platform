"""Compound native geometry evidence, without assuming one HIT equals a weld.

An original IDF can omit explicit weld HITs. Native fitting contours and two
independent run ports then supply additional constraints. Unmatched pages and
ambiguous contours stay unresolved; no nearest-point fallback is used.
"""
from collections import defaultdict
import math
from app.domain.geometry import point_key,projection,subtract,segment_distance
from app.domain.branches import is_wall_branch,WALL_KINDS
from app.services.port_matching import compatible_symbol


def unit(vector):
    length=math.hypot(*vector)
    return tuple(v/length for v in vector) if length>.05 else None


def axis_intervals(plot, origin, direction, low, high, tolerance, *, minimum_length=0):
    """Clip the nearly collinear strokes to the required search interval."""
    x, y = origin
    dx, dy = direction
    intervals = []
    for (ax, ay), (bx, by) in plot.segments:
        ax -= x
        ay -= y
        if abs(ax*dy-ay*dx) > tolerance:
            continue
        bx -= x
        by -= y
        if abs(bx*dy-by*dx) > tolerance:
            continue
        if minimum_length and math.hypot(bx-ax, by-ay) < minimum_length:
            continue
        lo, hi = sorted((ax*dx+ay*dy, bx*dx+by*dy))
        if hi > low and lo < high:
            intervals.append((max(low, lo), min(high, hi)))
    return sorted(intervals)


def axis_coverage(intervals, start, end):
    cursor, total = start, 0.
    for lo, hi in intervals:
        lo, hi = max(cursor, lo), min(end, hi)
        if hi > lo:
            total += hi - lo
            cursor = hi
    return total


def outward_axis_evidence(plot, root, direction):
    intervals = axis_intervals(plot, root, direction, 0, 3, .36)
    return axis_coverage(intervals, 0, 3) > 1.2


def axis_evidence(plot, origin, direction):
    intervals = axis_intervals(plot, origin, direction, -4, 4, .35, minimum_length=1)
    return axis_coverage(intervals, -4, 0) > 2.2 and axis_coverage(intervals, 0, 4) > 2.2


def outline_axis_tip(path,origin,direction):
    """Exit of the physical branch centreline, rather than a far face corner."""
    def cross(a,b):return a[0]*b[1]-a[1]*b[0]
    distances=[]
    for a,b in zip(path,path[1:]):
        edge=subtract(b,a);offset=subtract(a,origin);denominator=cross(direction,edge)
        if abs(denominator)<1e-9:continue
        along=cross(offset,edge)/denominator;fraction=cross(offset,direction)/denominator
        if along>1e-6 and -1e-6<=fraction<=1+1e-6:distances.append(along)
    distance=max(distances,default=0)
    return tuple(p+v*distance for p,v in zip(origin,direction)) if 1<distance<15 else None


def root_symbol_matches(symbol, origin, hit_points):
    if 'butt-symbol' not in symbol['kind'] or math.dist(symbol['point'], origin) >= .3:
        return False
    if hit_points is None or any(math.dist(origin, p) < .4 for p in hit_points):
        return True
    # A component hotspot can be written on the edge of the filled root glyph.
    if 'bounds' not in symbol:
        return False
    left, bottom, right, top = symbol['bounds']
    return any(left <= x <= right and bottom <= y <= top for x, y in hit_points)


def wall_contours(component,model,sheet,symbols,*,hit_points=None,capture_paths=False):
    """Native closed wall-fitting bodies, independent of a HIT's layout anchor."""
    if not component.segments:return []
    root=component.segments[0][1]
    branches=component.branch_ports or [p for p in component.ports if math.dist(p,root)>.15]
    if len(branches)!=1:return []
    direction=unit(projection(subtract(branches[0],root),model.options[41]))
    if not direction:return []
    hosts=[p for p in model.components if p.kind=='pipe' and len(p.ports)==2 and segment_distance(root,*p.ports)[0]<.15]
    axes=[unit(projection(subtract(p.ports[1],p.ports[0]),model.options[41])) for p in hosts]
    result={}
    for path in sheet.plot.paths:
        if not 5<=len(path)<=12 or path[0]!=path[-1]:continue
        origin=path[0]
        width=max(p[0] for p in path)-min(p[0] for p in path);height=max(p[1] for p in path)-min(p[1] for p in path)
        if not (1<width<15 and 1<height<15):continue
        if not any(root_symbol_matches(s,origin,hit_points) for s in symbols):continue
        if not any(axis and abs(axis[0]*direction[1]-axis[1]*direction[0])>.25 and axis_evidence(sheet.plot,origin,axis) for axis in axes):continue
        tip=outline_axis_tip(path,origin,direction)
        if tip is not None:
            body = (origin,tip,root,branches[0])
            key = point_key(origin),point_key(tip)
            if capture_paths:
                result[(*key,tuple(path))] = (*body,path)
            else:
                result[key] = body
    return list(result.values())


def wall_body(component,model,sheet,symbols):
    hits=[h.point for h in sheet.hits if h.reference==component.reference]
    if not hits:return []
    return wall_contours(component,model,sheet,symbols,hit_points=hits)


def locate_native_ports(model,sheets,welds,symbols_by_page,*,blocked=()):
    pending=[r for r in welds if not r.get('location') and r['weld_id'] not in blocked and not any(c.get('method') in {'native-weld-point-HIT','explicit-IDF-weld-HIT'} for c in r.get('location_candidates',[]))]
    proposed=defaultdict(dict)
    def offer(row,sheet,point,method,reference):
        location={'page':sheet.number,'x_mm':point[0],'y_mm':point[1],'method':method,'references':[reference]}
        proposed[row['weld_id']][(sheet.number,*point_key(point))]=location
    for part in model.components:
        rows=[r for r in pending if part.id in r['component_ids']]
        if not rows or not part.reference:continue
        for sheet in sheets:
            symbols=symbols_by_page[sheet.number]
            if is_wall_branch(part):
                bodies=wall_body(part,model,sheet,symbols)
                if len(bodies)!=1:continue
                root2,tip2,root3,tip3=bodies[0]
                for row in rows:
                    if row['kind'] in WALL_KINDS and math.dist(row['xyz_mm'],root3)<.15:offer(row,sheet,root2,'native-wall-root-contour-HIT',part.reference)
                    elif math.dist(row['xyz_mm'],tip3)<.15:offer(row,sheet,tip2,'native-branch-port-contour-HIT',part.reference)
            elif part.kind in {'tee','cross'} and part.segments and len(part.run_ports)==2:
                root=part.segments[0][1];vectors=[unit(projection(subtract(p,root),model.options[41])) for p in part.run_ports]
                if any(v is None for v in vectors) or sum(a*b for a,b in zip(*vectors))>-.99:continue
                ends=[[r for r in rows if r['kind']=='bw' and math.dist(r['xyz_mm'],port)<.15] for port in part.run_ports]
                if any(len(r)!=1 for r in ends):continue
                for hit in [h for h in sheet.hits if h.reference==part.reference]:
                    candidates=[]
                    for direction in vectors:
                        matches=[]
                        for symbol in symbols:
                            if not compatible_symbol(symbol,'bw'):continue
                            vx,vy=subtract(symbol['point'],hit.point);along=vx*direction[0]+vy*direction[1];across=abs(vx*direction[1]-vy*direction[0])
                            if 1<along<22 and across<=.35:matches.append((symbol['point'],along))
                        candidates.append(matches)
                    if not all(len(c)==1 for c in candidates):continue
                    a,b=candidates[0][0],candidates[1][0]
                    if math.dist(a[0],b[0])<2 or abs(a[1]-b[1])>1:continue
                    for rows_at_end,candidate in zip(ends,(a,b)):offer(rows_at_end[0],sheet,candidate[0],'native-tee-run-pair-HIT',part.reference)
    for row in pending:
        choices=list(proposed[row['weld_id']].values())
        if len(choices)==1:row.update(location=choices[0],location_status='located',location_candidates=choices)
    return welds


def branch_outline_tip(plot,center,direction):
    edges=set()
    for start,end in plot.segments:
        vectors=[subtract(p,center) for p in (start,end)]
        along=sorted(v[0]*direction[0]+v[1]*direction[1] for v in vectors)
        across=[v[0]*direction[1]-v[1]*direction[0] for v in vectors]
        if abs(along[0])>.3 or not 2<along[1]<16 or abs(across[0]-across[1])>.12:continue
        offset=sum(across)/2
        if .07<=abs(offset)<=.35:edges.add((round(along[1],3),round(offset,3)))
    tips=set()
    for distance,offset in edges:
        for other,opposite in edges:
            if offset*opposite<0 and abs(offset+opposite)<.12 and abs(distance-other)<.2:
                tips.add(point_key(tuple(c+v*(distance+other)/2 for c,v in zip(center,direction))))
    return next(iter(tips)) if len(tips)==1 else None


def locate_tee_branch_outlines(model,sheets,welds,symbols_by_page):
    """Verify a complete native three-port outline, allowing HIT axial drift."""
    pages={s.number:s for s in sheets};offered=defaultdict(dict)
    for part in model.components:
        if part.kind not in {'tee','cross'} or not part.segments or len(part.run_ports)!=2:continue
        root=part.segments[0][1]
        lengths=[math.dist(root,p) for p in part.run_ports]
        if min(lengths)<.15 or abs(lengths[0]-lengths[1])>max(.15,max(lengths)*.01):continue
        options=[]
        ends=[[r for r in welds if part.id in r['component_ids'] and math.dist(r['xyz_mm'],p)<.15 and r.get('location')] for p in part.run_ports]
        if all(len(values)==1 for values in ends):
            left,right=[values[0]['location'] for values in ends]
            if left['page']==right['page']:options.append((pages[left['page']],(left['x_mm'],left['y_mm']),(right['x_mm'],right['y_mm'])))
        vectors=[unit(projection(subtract(p,root),model.options[41])) for p in part.run_ports]
        if all(vectors) and sum(a*b for a,b in zip(*vectors))<-.99:
            for sheet in sheets:
                for hit in [h for h in sheet.hits if h.reference==part.reference]:
                    pairs=[]
                    for direction in vectors:
                        matches=[]
                        for symbol in symbols_by_page[sheet.number]:
                            if not compatible_symbol(symbol,'bw'):continue
                            x,y=subtract(symbol['point'],hit.point)
                            if 1<x*direction[0]+y*direction[1]<22 and abs(x*direction[1]-y*direction[0])<=.35:matches.append(symbol['point'])
                        pairs.append(matches)
                    if all(len(p)==1 for p in pairs):options.append((sheet,pairs[0][0],pairs[1][0]))
        for sheet,a,b in options:
            if math.dist(a,b)<2:continue
            center=tuple((x+y)/2 for x,y in zip(a,b));mapping={point_key(p):q for p,q in zip(part.run_ports,(a,b))}
            for port in part.branch_ports:
                direction=unit(projection(subtract(port,root),model.options[41]))
                run=unit(subtract(a,b))
                if direction and abs(direction[0]*run[1]-direction[1]*run[0])<.25:continue
                tip=branch_outline_tip(sheet.plot,center,direction) if direction else None
                if tip:mapping[point_key(port)]=tip
            if len(mapping)<=2:continue
            proposals=[];conflict=False
            for row in welds:
                if part.id not in row['component_ids'] or point_key(row['xyz_mm']) not in mapping:continue
                point=mapping[point_key(row['xyz_mm'])]
                if row.get('location'):
                    old=row['location']
                    if old['page']!=sheet.number or math.dist(point,(old['x_mm'],old['y_mm']))>.5:conflict=True
                    continue
                if any(c.get('method') in {'native-weld-point-HIT','explicit-IDF-weld-HIT'} for c in row.get('location_candidates',[])):conflict=True;continue
                location={'page':sheet.number,'x_mm':point[0],'y_mm':point[1],'method':'native-tee-three-port-outline','references':[part.reference]}
                proposals.append((row,location))
            if not conflict:
                for row,location in proposals:offered[row['weld_id']][(sheet.number,*point_key((location['x_mm'],location['y_mm'])))]=location
    for row in welds:
        values=list(offered[row['weld_id']].values())
        if row.get('location') or not values:continue
        row['location_candidates']=values
        if len(values)==1:row.update(location=values[0],location_status='located')
        else:row['location_status']='ambiguous'
    return welds
