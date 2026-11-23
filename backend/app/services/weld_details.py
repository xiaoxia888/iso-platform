"""Two-sided weld properties derived from geometry, materials and global data."""
from collections import defaultdict
import math
import re

from app.domain.geometry import point_key, segment_distance
from app.domain.weld_table import coordinate_text
from app.domain.branches import WALL_KINDS
from app.services.welds import is_weldable


def dn_mm(raw, unit):
    if unit == 'mm':
        return raw
    inches = raw/16
    pairs = {0.125:6,.25:8,.375:10,.5:15,.75:20,1:25,1.25:32,1.5:40,2:50,2.5:65,3:80,4:100,5:125,6:150,
             8:200,10:250,12:300,14:350,16:400,18:450,20:500,24:600,36:900}
    return pairs.get(round(inches, 4), '')


def physical_tubes(model):
    pipes = [part for part in model.components if part.kind == 'pipe' and len(part.ports) == 2]
    at = defaultdict(list)
    for part in pipes:
        for point in part.ports:
            at[point_key(point,1)].append(part)
    connections = {point_key(point,1) for part in model.components if part.kind in {'support','olet'} for point in part.ports[:1]}
    explicit = {point_key(point,1) for part in model.components if part.kind == 'weld' for point in part.ports}
    graph = defaultdict(set)
    for point, parts in at.items():
        if len(parts) != 2 or point in explicit:
            continue
        a,b = parts
        if point not in connections and a.reference != b.reference:
            continue
        if (a.material,a.bore,a.spec) != (b.material,b.bore,b.spec):
            continue
        va=tuple(y-x for x,y in zip(*a.ports));vb=tuple(y-x for x,y in zip(*b.ports))
        if abs(sum(x*y for x,y in zip(va,vb)))/max(math.hypot(*va)*math.hypot(*vb),1e-9) < .99999:
            continue
        graph[a.id].add(b.id);graph[b.id].add(a.id)
    by_id={part.id:part for part in pipes}; groups={}
    for part in pipes:
        if part.id in groups:continue
        todo=[part.id];seen=set()
        while todo:
            key=todo.pop()
            if key in seen:continue
            seen.add(key);todo.extend(graph[key]-seen)
        pieces=[by_id[key] for key in seen]
        endpoints=[point for piece in pieces for point in piece.ports]
        a,b=max(((a,b) for a in endpoints for b in endpoints),key=lambda pair:math.dist(*pair))
        for key in seen:groups[key]={'members':seen,'start':a,'end':b,'representative':min(pieces,key=lambda piece:piece.line)}
    return groups


def owner_pair(model, row, tubes):
    by_id={part.id:part for part in model.components}
    parts=[by_id[key] for key in row['component_ids'] if key in by_id and is_weldable(by_id[key])]
    if not parts:
        parts=[part for part in model.components if is_weldable(part) and any(math.dist(point,row['xyz_mm'])<.15 for point in part.ports)]
    if row['kind'] == 'bw':
        root_olets=[part for part in parts if part.kind=='olet' and math.dist(part.ports[0],row['xyz_mm'])<.15]
        if root_olets:parts=[part for part in parts if part.kind!='olet']
    unique={}
    for part in sorted(parts,key=lambda part:part.line):
        group=tubes.get(part.id)
        key=tuple(sorted(group['members'])) if group else part.id
        unique.setdefault(key,part)
    return list(unique.values())[:2]


def side_data(part, model, resolver, tubes, welds, root, split_side=None):
    material=model.materials.get(part.material,{})
    resolution=resolver.resolve(material.get('description',''),material.get('code',''),material.get('native_ref',''))
    description=material.get('description','')
    schedule=re.search(r'\bSCH\s*([0-9]+[S]?)\b',description,re.I)
    physical_key=part.id
    if part.kind=='pipe' and len(part.ports)==2:
        group=tubes.get(part.id,{'start':part.ports[0],'end':part.ports[-1]})
        a,b=group['start'],group['end']; length=math.dist(a,b)
        positions=[0.,1.]
        for weld in welds:
            if weld['kind']!='bw':continue
            gap,fraction=segment_distance(weld['xyz_mm'],a,b)
            if gap<.15 and 0<fraction<1:positions.append(fraction)
        _,fraction=segment_distance(root,a,b)
        bounds=sorted(set(positions))
        interval=next(((lo,hi) for lo,hi in zip(bounds,bounds[1:]) if lo-1e-7<=fraction<=hi+1e-7), (0,1))
        # At an inserted cut, choose the interval on this component's own side.
        center=tuple((x+y)/2 for x,y in zip(*part.ports))
        _,center_fraction=segment_distance(center,a,b)
        if any(abs(fraction-bound)<1e-7 for bound in bounds[1:-1]):
            interval=next(((lo,hi) for lo,hi in zip(bounds,bounds[1:]) if lo-1e-7<=center_fraction<=hi+1e-7),(0,1))
        if split_side is not None:
            index=min(range(len(bounds)),key=lambda i:abs(bounds[i]-fraction))
            interval=(bounds[index-1],bounds[index]) if split_side==0 else (bounds[index],bounds[index+1])
        quantity=round(length*(interval[1]-interval[0])/1000,3);unit='米';origin=part.ports[0]
        physical_key=':'.join([group.get('representative',part).id,*[f'{bound:.10f}' for bound in interval]])
    elif part.kind=='pipe':
        # Degenerate tube markers have no measurable stock length. Preserve
        # their material data without treating the point as a two-ended tube.
        quantity=0;unit='米';origin=part.ports[0]
    else:
        quantity=1;unit='个'
        origin=part.segments[0][1] if part.kind in {'elbow','bend','tee','cross','olet'} else tuple(sum(point[axis] for point in part.ports)/len(part.ports) for axis in range(3))
    return {'component_id':part.id,'physical_key':physical_key,'code':material.get('code',''),'description':description,'grade':resolution.get('name',''),
            'resolution':resolution,'schedule':'SCH'+schedule[1].upper() if schedule else '', 'spec':part.spec,
            'quantity':quantity,'unit':unit,'coordinate':list(origin),'dn':dn_mm(part.bore,model.bore_unit)}


def enrich_welds(model, welds, resolver, dimensions):
    tubes=physical_tubes(model)
    sizes={round(row['dn'],4):row for row in dimensions}
    for row in welds:
        pair=owner_pair(model,row,tubes)
        split=False
        if len(pair)==1 and pair[0].id in tubes and row['kind']=='bw':
            group=tubes[pair[0].id]
            gap,fraction=segment_distance(row['xyz_mm'],group['start'],group['end'])
            split=gap<.15 and 1e-7<fraction<1-1e-7
            if split:pair=pair*2
        sides=[side_data(part,model,resolver,tubes,welds,row['xyz_mm'],i if split else None) for i,part in enumerate(pair)]
        if len(sides)==1 and row.get('boundary_peer'):
            from app.domain.models import Component,Pipeline
            peer=row['boundary_peer'];part=Component(**peer['part'])
            remote=Pipeline(peer['pipeline'],'',[],(0,0,0),peer['bore_unit'],[part],{part.material:peer['material']},{},[])
            side=side_data(part,remote,resolver,physical_tubes(remote),[],peer['xyz_mm'])
            previous=next((value for value in peer.get('sides',[]) if value.get('component_id')==part.id),{})
            for key in ('quantity','unit','coordinate','physical_key'):
                if key in previous:side[key]=previous[key]
            side.update(pipeline=peer['pipeline'],job_id=peer['job_id'])
            sides.append(side)
        dn=dn_mm(row['bore_raw'],row['bore_unit'])
        if not dn:dn=min((side['dn'] for side in sides if side['dn']),default='')
        size=sizes.get(round(dn,4)) if dn else None
        od=size['od_mm'] if size else ''
        if row['kind'] in WALL_KINDS:
            host=max((side['dn'] for side in sides if side['dn']),default=dn)
            host_size=sizes.get(round(host,4)) if host else None
            if host_size and size and host!=dn:od=f'{host_size["od_mm"]:g}+{size["od_mm"]:g}'
        details={'公称直径':dn,'焊点外径':od,'英制':size['nps'] if size else '',
                 '管路等级':'+'.join(dict.fromkeys(side['spec'] for side in sides if side['spec']))}
        for i,side in enumerate(sides,1):
            for column,key in [('壁厚系列','schedule'),('材质','grade'),('焊接材料','code'),('描述','description'),('数量','quantity'),('单位','unit')]:
                details[column+str(i)]=side[key]
            details[f'元件{i}坐标']=coordinate_text(side['coordinate'])
        row['sides'],row['details']=sides,details
        row['outer_diameter_source']=size['source'] if size else '全局口径规格未维护'
