"""Recover a straight valve's two native ports as one geometric constraint."""
from collections import defaultdict
import math
from app.domain.geometry import projection,subtract,point_key
from app.domain.connections import ConnectionResolver,END_KIND
from app.services.native_port_geometry import outward_axis_evidence


def _unit(vector):
    length=math.hypot(*vector)
    return tuple(v/length for v in vector) if length>.05 else None


def valve_outlines(plot,symbols=()):
    """Closed bow-tie bodies have crossing legs; socket/arrow boxes do not."""
    result={}
    outline_faces={}
    def cross(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    for index,path in enumerate(plot.paths):
        if len(path)!=6 or path[0]!=path[-1] or len(set(path))!=5:continue
        root,a,b,c,d,_=path
        if math.dist(root,tuple((x+y)/2 for x,y in zip(a,d)))>.16:continue
        if cross(a,b,c)*cross(a,b,d)>=0 or cross(c,d,a)*cross(c,d,b)>=0:continue
        tip=tuple((x+y)/2 for x,y in zip(b,c));length=math.dist(root,tip)
        if not 2.2<length<24:continue
        if abs(math.dist(a,d)-math.dist(b,c))>.5:continue
        center=tuple((x+y)/2 for x,y in zip(root,tip))
        outline_faces[index]=(root,tip)
        result[tuple(sorted((point_key(root,2),point_key(tip,2))))]=(root,tip,center)
    # Check/plug valves have an asymmetric outline rather than a bow tie.
    # Their body path explicitly visits both native connection-glyph origins.
    # A pipe's thin repeated strokes are excluded by transverse body width.
    ports=defaultdict(list)
    for symbol in symbols:
        point=symbol['point']
        x,y=map(math.floor,point)
        for dx in (-1,0,1):
            for dy in (-1,0,1):
                ports[x+dx,y+dy].append(point)
    for index,path in enumerate(plot.paths):
        if not 5<=len(path)<=20 or path[0]!=path[-1]:continue
        contacts=[*path,*[tuple((x+y)/2 for x,y in zip(a,b)) for a,b in zip(path,path[1:])]]
        ends={}
        for contact in contacts:
            for point in ports.get(tuple(map(math.floor,contact)),()):
                if math.dist(contact,point)<.16:ends[point_key(point,2)]=point
        ends=list(ends.values())
        if len(ends)!=2:continue
        a,b=ends;length=math.dist(a,b)
        if not 2.2<length<24:continue
        direction=_unit(subtract(b,a))
        across=[v[0]*direction[1]-v[1]*direction[0] for p in path for v in [subtract(p,a)]]
        if not 1<max(across)-min(across)<10:continue
        if faces:=outline_faces.get(index):
            observed=(a,b) if math.dist(faces[0],a)<math.dist(faces[0],b) else (b,a)
            if all(math.dist(face,point)<=.15 for face,point in zip(faces,observed)):
                # PLT face midpoints can differ from their weld glyph by pen rounding.
                # Two readings of the same body outline are one pair of ports.
                result.pop(tuple(sorted(point_key(point,2) for point in faces)),None)
        center=tuple((x+y)/2 for x,y in zip(a,b))
        result[tuple(sorted((point_key(a,2),point_key(b,2))))]=(a,b,center)
    return list(result.values())


def valve_port_choices(model,sheets,welds,symbols_by_page=None):
    """Offer endpoint pairs, never a valve centre or a nearest standalone dot.

    A displaced HIT needs pipe-axis evidence outside both native end faces.
    Multiple plausible bodies remain multiple candidates for the caller.
    """
    parts=[p for p in model.components if p.kind=='valve' and len(p.ports)==2 and p.reference]
    if not parts:return {}
    from app.services.plot_symbols import native_weld_symbols
    resolver=ConnectionResolver(model);out=defaultdict(dict)
    outlines={s.number:valve_outlines(s.plot,(symbols_by_page or {}).get(s.number) or native_weld_symbols(s.plot)) for s in sheets}
    proposals=[]
    for part in parts:
        direction=_unit(projection(subtract(part.ports[1],part.ports[0]),model.options[41]))
        if direction is None:continue
        rows=[]
        for index,port in enumerate(part.ports):
            endpoint=resolver.port(part,port)
            if endpoint['end_type'] not in END_KIND:continue
            rows.extend((row,index) for row in welds if part.id in row['component_ids'] and math.dist(row['xyz_mm'],port)<.15)
        for sheet in sheets:
            hits=[hit.point for hit in sheet.hits if hit.reference==part.reference]
            choices=[]
            for a,b,center in outlines[sheet.number]:
                native=_unit(subtract(b,a))
                if abs(sum(x*y for x,y in zip(native,direction)))<.985:continue
                distance=min((math.dist(center,h) for h in hits),default=math.inf)
                if distance>12:continue
                if sum(x*y for x,y in zip(native,direction))<0:a,b=b,a
                if distance>1.2 and not (outward_axis_evidence(sheet.plot,a,tuple(-v for v in direction)) and outward_axis_evidence(sheet.plot,b,direction)):continue
                identity=(sheet.number,*sorted((point_key(a,2),point_key(b,2))))
                choices.append((distance,a,b,identity))
            # A HIT near one body unambiguously identifies that component;
            # otherwise all pipe-corroborated bodies remain candidates.
            closest=min((value[0] for value in choices),default=math.inf)
            if closest<=1.2:choices=[value for value in choices if value[0]<=closest+.4]
            proposals.append({'part':part.id,'sheet':sheet.number,'rows':rows,'choices':choices})
    # Native HITs and unique endpoint pairs reserve a body for one component.
    # A nearby second valve must not steal those same two paper ports.
    reserved={}
    while True:
        singles=defaultdict(set)
        for proposal in proposals:
            available=[c for c in proposal['choices'] if reserved.get(c[3],proposal['part'])==proposal['part']]
            proposal['choices']=available
            if len(available)==1:singles[available[0][3]].add(proposal['part'])
        new={key:next(iter(owners)) for key,owners in singles.items() if len(owners)==1 and key not in reserved}
        if not new:break
        reserved.update(new)
    for proposal in proposals:
        for distance,a,b,identity in proposal['choices']:
            if reserved.get(identity,proposal['part'])!=proposal['part']:continue
            for row,index in proposal['rows']:
                point=(a,b)[index]
                location={'page':proposal['sheet'],'x_mm':point[0],'y_mm':point[1],
                          'method':'native-valve-port-outline-HIT','references':[next(p.reference for p in parts if p.id==proposal['part'])],
                          'hit_distance_mm':round(distance,3)}
                out[row['weld_id']][(proposal['sheet'],*point_key(point,2))]=location
    return {key:list(values.values()) for key,values in out.items()}
