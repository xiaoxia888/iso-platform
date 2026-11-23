"""Build stable, editable typed objects and their independent business tables."""
from collections import defaultdict
from copy import deepcopy
import re

from app.domain.component_numbering import ComponentNumbering
from app.domain.geometry import stable_id
from app.services.weld_details import dn_mm
from app.domain.models import InputError
from .tables import COLUMNS,refresh_cells
from .topology import topology_ranks,object_sort
from .joints import flange_groups,pressure,face,bolt_members


def part_point(part):
    if part.kind=='support':return tuple(part.ports[0])
    return tuple(sum(p[a] for p in part.ports)/len(part.ports) for a in range(3))


def description(model,part):return model.materials.get(part.material,{}).get('description','') if part else ''
def material_code(model,part):return model.materials.get(part.material,{}).get('code','') if part else ''
def spec(model,part):
    bore=dn_mm(part.bore,model.bore_unit)
    return f'DN{bore:g}' if bore else ''
def joined(values):return '；'.join(dict.fromkeys(str(v) for v in values if v!='' and v is not None))


def build_objects(model,settings=None,previous=(),*,active_types=(),renumber_types=(),unit_no=''):
    settings=ComponentNumbering.model_validate(settings or {})
    rows=[];old={r['object_id']:r for r in previous}
    def add(kind,target,members,identity=None):
        row={'object_id':stable_id(model.name,kind,identity or target.id),'object_type':kind,
             'number':'','number_source':'none','source_line':target.line,'xyz_mm':list(part_point(target)),
             'target_component_id':target.id,'target_reference':target.reference,
             'component_ids':[p.id for p in members],
             'members':[{'component_id':p.id,'reference':p.reference,'xyz_mm':list(part_point(p)),
                         'code':material_code(model,p),'description':description(model,p),**p.attributes} for p in members],
             'enabled':kind in active_types,'kind':target.skey,'location':None,'location_status':'unresolved',
             'location_candidates':[],'review_notes':[],
             'cells':dict.fromkeys(COLUMNS[kind],'')}
        row['cells'].update({'单元号':unit_no,'管线号':model.name,'材料代码':material_code(model,target),
                             '材料描述':description(model,target),'规格':spec(model,target)})
        row['cells']={key:row['cells'].get(key,'') for key in COLUMNS[kind]}
        rows.append(row);return row
    for part in model.components:
        if part.kind=='valve':add('valve',part,[part])
    supports=defaultdict(list)
    for part in model.components:
        if part.kind=='support':supports[tuple(f'{v:.3f}' for v in part_point(part))].append(part)
    for key,members in supports.items():
        target=min(members,key=lambda p:p.line);row=add('support',target,members,key)
        row['cells'].update({'材料代码':joined(material_code(model,p) for p in members),
                             '材料描述':joined(description(model,p) or p.attributes.get('-37','') for p in members),
                             '支架图集号':joined(p.attributes.get('-37','') for p in members),
                             '支架设计编号':joined(p.attributes.get('-22','') for p in members),
                             '支架规格':joined(spec(model,p) for p in members)})
    records={r.line:r for r in model.records}
    for group in flange_groups(model):
        target=group['target'];gasket=group['gasket'];rep=group['representative'];bolts=group['bolts']
        identity=group.get('identity') or (gasket.id if gasket and group['pair_kind'] not in {'FLANGE','BLIND'} else target.id)
        row=add('flange',target,group['parts'],identity)
        row.update(pair_kind=group['pair_kind'],gasket_component_id=gasket.id if gasket else None,
                   bolt_component_ids=[b.id for b in bolts],equipment_connection=group.get('equipment_connection',''))
        if gasket:row['members'].append({'component_id':gasket.id,'reference':gasket.reference,
                                        'xyz_mm':list(part_point(gasket)),'role':'gasket'})
        text=description(model,rep)+' '+description(model,gasket)
        bolts=bolt_members(model,bolts)
        quantities=[]
        for bolt in bolts:
            flags=records[bolt.line].flags
            if re.fullmatch(r'\d+',flags) and int(flags)>0:quantities.append(int(flags))
        row['cells'].update({'材料代码':material_code(model,rep),'材料描述':description(model,rep),
                             '规格':spec(model,rep),'压力':pressure(text),'密封面形式':face(text),
                             '螺栓材料描述':joined(description(model,b) for b in bolts),
                             '螺栓规格':joined(material_code(model,b) for b in bolts),
                             '螺栓数量':sum(quantities) if quantities and len(quantities)==len(bolts) else '',
                             '垫片材料描述':description(model,gasket),'垫片规格':spec(model,gasket) if gasket else '',
                             '垫片数量':1 if gasket else ''})
        if group['pair_kind'] in {'FLANGE','BLIND'}:
            row['review_notes'].append('未取得完整的双侧法兰连接证据，按独立法兰编号；仅保留已确认的垫片和螺栓信息。')
    ranks=topology_ranks(model,rows)
    result=[]
    for kind in COLUMNS:
        selected=sorted((r for r in rows if r['object_type']==kind),key=lambda r:object_sort(r,ranks))
        occupied=set()
        for row in selected:
            prior=old.get(row['object_id'],{})
            if prior.get('number_source')=='manual' and prior.get('manual_number'):
                row.update(number_source='manual',manual_number=prior['manual_number'],number=prior['manual_number'])
                if row['number'] in occupied:raise InputError('同类元件存在重复的手动编号，请先修正。')
                occupied.add(row['number'])
            elif prior.get('number') and kind not in renumber_types:
                row.update(number_source='auto',number=prior['number']);occupied.add(row['number'])
            if prior.get('location_status')=='manual':
                row.update(location=deepcopy(prior['location']),location_status='manual')
        option=getattr(settings,kind)
        for sequence,row in enumerate(selected,1):
            row['sequence']=sequence
            if not row['number'] and kind in active_types:
                counter=option.start+sequence-1
                while option.prefix+str(counter) in occupied:counter+=1
                row['number']=option.prefix+str(counter);row['number_source']='auto';occupied.add(row['number'])
            row['enabled']=bool(row['enabled'] and row['number'])
            refresh_cells(row)
        result.extend(selected)
    return result
