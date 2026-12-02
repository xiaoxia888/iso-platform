"""Chengda flange management: connected faces, not every flange symbol."""
import math
import re
from app.domain.connections import ConnectionResolver


def pressure(text):
    for pattern,prefix in [(r'\b(?:CL|CLASS)\s*(\d+(?:\.\d+)?)','CL'),
                           (r'\bPN\s*(\d+(?:\.\d+)?)','PN'),(r'#\s*(\d+(?:\.\d+)?)','CL'),
                           (r'(?<![A-Z0-9.])(\d+(?:\.\d+)?)\s*(?:LBS?\b|#(?!\s*\d))','CL')]:
        if match:=re.search(pattern,text,re.I):return prefix+match[1]
    return ''


def bolt_members(model, parts):
    """IDF 115 also lists nuts and washers; these are not additional bolts."""
    def is_bolt(part):
        text = model.materials.get(part.material,{}).get('description','')
        return bool(re.search(r'\b(?:BOLTS?|STUDS?|THREADED\s+RODS?)\b|螺栓|螺柱', text, re.I)) or not bool(
            re.search(r'\b(?:NUTS?|WASHERS?)\b|螺母|垫圈', text, re.I))
    return [part for part in parts if is_bolt(part)]


def face(text):
    match=re.search(r'(?<![A-Z])(?:RJ|RTJ|RF|FF|FM|MFM|TG)(?![A-Z])',text.upper())
    return match[0] if match else ''


def gasket_bolts(model):
    # IDF115 belongs to its preceding110 before another physical component.
    bolts={};current=None
    for part in sorted(model.components,key=lambda p:p.line):
        if part.kind=='gasket':current=part.id;bolts[current]=[]
        elif part.kind=='bolt':
            if current:bolts[current].append(part)
        else:current=None
    return bolts


def flange_groups(model):
    parts=model.components
    managed={p.id:p for p in parts if p.kind=='flange'}
    resolver=ConnectionResolver(model)
    used=set();groups=[];partial={}
    bolts=gasket_bolts(model)
    for gasket in (p for p in parts if p.kind=='gasket' and len(p.ports)==2):
        sides=[]
        for point in gasket.ports:
            candidates=[p for p in parts if p.id!=gasket.id and p.kind not in {'gasket','support','bolt','weld'}
                        and any(math.dist(point,port)<.15 for port in p.ports)
                        and (p.id in managed or resolver.port(p,point)['end_type'].startswith(('FL','FW')))]
            sides.append(candidates)
        for side in sides:
            if len(side)==1 and side[0].id in managed:
                partial.setdefault(side[0].id,[]).append(gasket)
        if any(len(side)>1 for side in sides):continue
        connected=[side[0] for side in sides if side]
        if not connected or len({p.id for p in connected})!=len(connected):continue
        members=[p for p in connected if p.id in managed]
        if any(p.id in used for p in members):continue
        integrated=[p for p in connected if p.id not in managed]
        if integrated:
            target=gasket;representative=min(integrated,key=lambda p:p.line)
            pair_kind='FLANGED-COMPONENT-JOINT'
        else:
            if len(connected)!=2:continue
            normals=[p for p in members if p.skey.upper()!='FLBL']
            if not normals:continue
            representative=min(normals,key=lambda p:p.line);target=representative
            pair_kind='FLANGE-BLIND' if len(normals)==1 else 'FLANGE-FLANGE'
        used.update(p.id for p in members)
        groups.append({'target':target,'representative':representative,'parts':connected,
                       'gasket':gasket,'bolts':bolts.get(gasket.id,[]),'pair_kind':pair_kind})
    for part in managed.values():
        if part.id not in used:
            candidates=partial.get(part.id,[]);gasket=candidates[0] if len(candidates)==1 else None
            equipment=gasket.attributes.get('equipment_connection','') if gasket else ''
            groups.append({'target':gasket if equipment else part,'representative':part,'parts':[part],
                           'identity':part.id,'equipment_connection':equipment,
                           'gasket':gasket,'bolts':bolts.get(gasket.id,[]) if gasket else [],
                           'pair_kind':'EQUIPMENT-JOINT' if equipment else 'BLIND' if part.skey.upper()=='FLBL' else 'FLANGE'})
    return groups
