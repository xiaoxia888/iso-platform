"""Classify a physical connection from its participating component ports."""
import math

from app.domain.branches import is_wall_branch
from app.domain.skeys import get_skey_catalogue
from app.domain.pdms_symbols import standard_symbol, specific_end_evidence

NON_WELD = {'FL', 'FLRF', 'FLFF', 'FLRJ', 'CP', 'PL', 'PE', 'NONE', 'END', 'LC'}
END_KIND = {'BW':'bw', 'SW':'sw', 'SC':'scw', 'TH':'scw', 'PT':'scw'}
SUPPORT_KEYS = {'MAK5', '01HG', 'PLAT', 'CLIN', 'MAKO'}


def port_number(component, point):
    for index, port in enumerate(component.run_ports, 1):
        if math.dist(point, port)<.15: return index
    for index, port in enumerate(component.branch_ports, 3):
        if math.dist(point, port)<.15: return index
    if component.run_ports or component.branch_ports: return 28
    for index, port in enumerate(component.ports, 1):
        if math.dist(point, port)<.15: return index
    return 28


def reference_connection(components):
    return all(c.idf_flags == '1200000' for c in components) or any(
        c.kind == 'instrument' and c.idf_flags == '1000000' for c in components)


class ConnectionResolver:
    def __init__(self, model):
        self.model = model
        self.gasket_points = [p for c in model.components if c.kind == 'gasket' for p in c.ports]
        catalogue = get_skey_catalogue()
        self.definitions = {}
        self.unresolved = {}
        for component in model.components:
            description = model.materials.get(component.material, {}).get('description', '')
            ends = tuple(value if value in END_KIND or value in NON_WELD else ''
                         for i in range(1,5) for value in [component.end_types.get(i,'').upper()])
            decision=catalogue.resolution(component.skey,kind=component.kind,description=description,end_types=ends)
            definition=decision['definition']
            standard=standard_symbol(component)
            self.definitions[component.id]=standard if standard and not specific_end_evidence(definition) else definition
            self.unresolved[component.id]=decision['unresolved']

    def _flange_port(self, component, point, default):
        if len(component.ports) == 2:
            # A gasket is stronger evidence of the face than a neighbouring flange.
            sides = [any(math.dist(port, gasket) < .15 for gasket in self.gasket_points) for port in component.ports]
            if sides.count(True) == 1:
                return 2 if math.dist(point, component.ports[sides.index(True)]) < .15 else 1
        contacts = [other for other in self.model.components if other.id!=component.id
                    and other.kind not in {'weld','support','bolt'}
                    and any(math.dist(point,p)<.15 for p in other.ports)]
        if any(other.kind=='gasket' or other.kind=='flange' or other.skey.endswith('FL') for other in contacts): return 2
        if contacts: return 1
        for other_point in component.ports:
            if math.dist(point,other_point)<.15: continue
            others = [other for other in self.model.components if other.id!=component.id
                      and other.kind not in {'weld','support','bolt'}
                      and any(math.dist(other_point,p)<.15 for p in other.ports)]
            if any(other.kind=='gasket' or other.kind=='flange' or other.skey.endswith('FL') for other in others): return 1
            if others: return 2
        return default

    def port(self, component, point):
        number = port_number(component,point)
        entry = self.definitions.get(component.id)
        key = component.skey.upper()
        native = component.end_types.get(number)
        if native and native.upper() in END_KIND | dict.fromkeys(NON_WELD):
            return {'component_id':component.id,'p_point':number,'end_type':native.upper(),
                    'source':component.end_type_source or 'native-port','item':entry['item'] if entry else ''}
        if component.kind=='pipe':
            end, source = 'BW', 'idf-tube'
        elif component.kind in {'gasket','bolt','support'} or key in SUPPORT_KEYS:
            end, source = 'NONE', 'non-weld-component'
        elif component.kind=='weld':
            end, source = (key,'idf-explicit-weld') if key in END_KIND else ('','idf-weld-status')
        elif entry:
            if component.kind=='flange': number = self._flange_port(component, point, number)
            end, source = entry['ends'][min(number,4)-1], entry['source']
        else:
            token = key[-2:]
            end, source = (token if token in END_KIND or token in NON_WELD else 'BW'), 'skey-standard' if token in END_KIND|dict.fromkeys(NON_WELD) else 'unresolved-default'
        result = {'component_id':component.id,'p_point':number,'end_type':end,'source':source,
                  'item':entry['item'] if entry else ''}
        if entry:
            result.update({field:entry[field] for field in ('pattern','source_line','condition','source_sha256','source_url') if field in entry})
        uncertain=[alternative for alternative in self.unresolved.get(component.id,())
                   if alternative['ends'][min(number,4)-1]!=end or
                   (is_wall_branch(component) and alternative['item']!=result['item'])]
        if uncertain:
            result['unresolved_conditions']=sorted({value for alt in uncertain for value in (
                alt['condition'],alt['end_condition']) if value})
        return result

    def resolve(self, components, point):
        components = list({c.id:c for c in components}.values())
        ports = [self.port(component,point) for component in components]
        result = {'kind':None, 'ports':ports, 'review_notes':[]}
        if any(value.upper() not in END_KIND | dict.fromkeys(NON_WELD)
               for c in components for value in c.end_types.values() if value):
            result['review_notes'].append('原生连接代码尚未通过 COCO/CKEY 归一化，已使用 SKEY 定义，请复核。')
        if any(p.get('unresolved_conditions') for p in ports):
            result['review_notes'].append('SKEY 存在缺少判定信息的条件定义，可能影响端口类型，请复核。')
        for component in components:
            if is_wall_branch(component) and component.segments and math.dist(point,component.segments[0][1])<.15:
                entry = self.definitions.get(component.id)
                item = entry['item'] if entry else ''
                if component.kind=='olet' and item not in {'PIPE','OLET','BOSS','RFPAD'}: item='OLET'
                result['kind'] = {'PIPE':'seton','BOSS':'boss','OLET':'olet','RFPAD':'pad'}.get(item,'tap')
                return result
        explicit = [p for p in ports if p['source']=='idf-explicit-weld']
        if explicit:
            kinds = {END_KIND.get(p['end_type'],'bw') for p in explicit}
            if len(kinds)>1: result['review_notes'].append('同一接口存在不同类型的显式焊口，请复核源文件。')
            result['kind'] = next((kind for kind in ('scw','sw','bw') if kind in kinds), 'bw')
            # The actual fitting end decides the joint type when it is known.
            observed = {p['end_type'] for c, p in zip(components, ports) if c.kind not in {'weld', 'pipe'}
                        and p['source'] not in {'non-weld-component', 'unresolved-default'}
                        and not p.get('unresolved_conditions') and any(math.dist(point, x) < .15 for x in c.ports)}
            if len(observed) == 1:
                end_type = next(iter(observed))
                if end_type in END_KIND:
                    kind = END_KIND[end_type]
                    if kind == 'bw' and any((self.definitions.get(c.id) or {}).get('variant') == 'SO' for c in components):
                        kind = 'so'
                    result['kind'] = kind
            return result
        active = [p for p in ports if p['source'] not in {'non-weld-component','idf-weld-status'}]
        if not active:
            if any(p['source']=='idf-weld-status' for p in ports):
                result['kind']='bw'
                result['review_notes'].append('显式焊口缺少可确认的连接端形式，暂按对接口处理，请复核。')
            return result
        if any(p['end_type'].startswith('FL') or p['end_type'] in {'CP','LC','END','NONE'} for p in active):
            return result
        # A pipe-shaped set-on leg remains a tube, rather than a PE joint.
        if all(p['item']=='PIPE' or c.kind=='pipe' for p,c in zip(ports,components)):
            result['kind']='bw'
        elif any(p['end_type']=='SC' or p['end_type']=='PT' or p['end_type']=='TH' for p in active): result['kind']='scw'
        elif any(p['end_type']=='SW' for p in active): result['kind']='sw'
        elif any(p['end_type'] in {'PL','PE'} for p in active): return result
        else: result['kind']='bw'
        if result['kind']=='bw' and any(c.kind=='flange' and (self.definitions.get(c.id) or {}).get('variant')=='SO' for c in components):
            result['kind']='so'
        if any(p['source']=='unresolved-default' for p in ports):
            result['review_notes'].append('SKEY 缺少可确认的端口定义，暂按对接口处理，请复核。')
        return result
