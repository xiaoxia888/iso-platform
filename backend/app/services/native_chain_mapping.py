"""Match a repeated branch chain as a whole when schematic spacing changes.

HIT supplies sheet ownership, direction and axis, not an exact port position.
Three or more collinear, physically connected branches must match the same
number of native fitting bodies in the same order. Extra/missing contours,
cross-axis shifts, inverted order and authoritative conflicts reject the chain.
No individual nearest-symbol assignment is made.
"""
from collections import defaultdict
import math
from app.domain.branches import is_wall_branch,WALL_KINDS
from app.domain.geometry import subtract,projection,point_key,segment_distance
from app.services.native_port_geometry import wall_contours,unit


def scalar(point,axis):return sum(x*y for x,y in zip(point,axis))


def context(part,model):
    if not part.segments or len(part.branch_ports)!=1:return None
    root=part.segments[0][1]
    axes=set()
    for pipe in model.components:
        if pipe.kind!='pipe' or len(pipe.ports)!=2 or segment_distance(root,*pipe.ports)[0]>.15:continue
        vector=unit(subtract(pipe.ports[1],pipe.ports[0]))
        if not vector:continue
        if next(v for v in vector if abs(v)>1e-6)<0:vector=tuple(-v for v in vector)
        axes.add(point_key(vector,5))
    if len(axes)!=1:return None
    axis=next(iter(axes));paper=unit(projection(axis,model.options[41]))
    branch=unit(projection(subtract(part.branch_ports[0],root),model.options[41]))
    if not paper or not branch:return None
    offset=tuple(x-scalar(root,axis)*v for x,v in zip(root,axis))
    return (point_key(axis,5),point_key(offset,1),point_key(branch,3)),root,axis,paper


def connected(model,roots,axis):
    origin=roots[0];intervals=[]
    for part in model.components:
        if part.kind not in {'pipe','tee','cross','flange','reducer','valve','misc'}:continue
        on_axis=[]
        for point in part.ports:
            vector=subtract(point,origin);distance=scalar(vector,axis)
            if math.dist(vector,tuple(distance*v for v in axis))<.15:on_axis.append(distance)
        if len(on_axis)>=2:intervals.append((min(on_axis),max(on_axis)))
    low,high=sorted(scalar(subtract(r,origin),axis) for r in (roots[0],roots[-1]))
    cursor=low
    for a,b in sorted(intervals):
        if b<cursor:continue
        if a>cursor+.15:return False
        cursor=max(cursor,b)
        if cursor>=high-.15:return True
    return False


def locate_wall_chains(model,sheets,welds,symbols_by_page,*,blocked=()):
    groups=defaultdict(list);offered=defaultdict(dict)
    for part in model.components:
        if not is_wall_branch(part):continue
        value=context(part,model)
        if value:groups[value[0]].append((part,*value[1:]))
    for members in groups.values():
        if len(members)<3:continue
        members.sort(key=lambda item:scalar(item[1],item[2]))
        if not connected(model,[m[1] for m in members],members[0][2]):continue
        for sheet in sheets:
            hits=defaultdict(list)
            for hit in sheet.hits:hits[hit.reference].append(hit.point)
            current=[m for m in members if m[0].reference in hits]
            if len(current)<3 or any(len(hits[m[0].reference])!=1 for m in current):continue
            direction=current[0][3];origin=hits[current[0][0].reference][0]
            positions=[scalar(subtract(hits[m[0].reference][0],origin),direction) for m in current]
            if any(b-a<.5 for a,b in zip(positions,positions[1:])):continue
            if any(abs(v[0]*direction[1]-v[1]*direction[0])>.65 for v in (subtract(hits[m[0].reference][0],origin) for m in current)):continue
            bodies=wall_contours(current[0][0],model,sheet,symbols_by_page[sheet.number])
            bodies=[b for b in bodies if abs((b[0][0]-origin[0])*direction[1]-(b[0][1]-origin[1])*direction[0])<=.65
                    and positions[0]-22<=scalar(subtract(b[0],origin),direction)<=positions[-1]+22]
            bodies.sort(key=lambda b:scalar(b[0],direction))
            if len(bodies)!=len(current):continue
            if any(math.dist(body[0],hits[item[0].reference][0])>22 for item,body in zip(current,bodies)):continue
            refs=[m[0].reference for m in current];proposals=[];conflict=False
            for (part,root,_,_),body in zip(current,bodies):
                for row in welds:
                    if part.id not in row['component_ids'] or row['weld_id'] in blocked:continue
                    if row['kind'] in WALL_KINDS and math.dist(row['xyz_mm'],root)<.15:point=body[0]
                    elif math.dist(row['xyz_mm'],part.branch_ports[0])<.15:point=body[1]
                    else:continue
                    if row.get('location'):
                        location=row['location']
                        if location['page']!=sheet.number or math.dist(point,(location['x_mm'],location['y_mm']))>.5:conflict=True
                        continue
                    if any(c.get('method') in {'native-weld-point-HIT','explicit-IDF-weld-HIT'} for c in row.get('location_candidates',[])):conflict=True;continue
                    proposals.append((row,point))
            if conflict:continue
            for row,point in proposals:
                location={'page':sheet.number,'x_mm':point[0],'y_mm':point[1],'method':'native-ordered-branch-chain','references':refs}
                offered[row['weld_id']][(sheet.number,*point_key(point))]=location
    for row in welds:
        values=list(offered[row['weld_id']].values())
        if row.get('location') or not values:continue
        row['location_candidates']=values
        if len(values)==1:row.update(location=values[0],location_status='located')
        else:row['location_status']='ambiguous'
    return welds
