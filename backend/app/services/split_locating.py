"""Locate cuts on the closest proven native pipe interval, without adding glyphs."""
from collections import defaultdict
import math
from app.domain.geometry import point_key,segment_distance,interpolate
from app.services.native_axis_anchors import support_controls


def locate_splits(model,sheets,welds,axis_check,*,support_points=None):
    if not any(r['source']=='split' and not r.get('location') for r in welds):return welds
    controls=[(r['xyz_mm'],r['location']) for r in welds if r['source']!='split' and r.get('location')]
    controls.extend(support_controls(model,sheets) if support_points is None else support_points)
    parts={p.id:p for p in model.components};pages={s.number:s for s in sheets}
    for row in welds:
        if row['source']!='split' or row.get('location'):continue
        if any(value.get('method') in {'native-weld-point-HIT','explicit-IDF-weld-HIT'} for value in row.get('location_candidates',[])):continue
        if not row.get('component_ids'):continue
        component=parts.get(row['component_ids'][0])
        if component is None or len(component.ports)!=2:continue
        a,b=row.get('stock_ends_mm',component.ports);_,fraction=segment_distance(row['xyz_mm'],a,b)
        anchors=defaultdict(list)
        for xyz,location in controls:
            gap,at=segment_distance(xyz,a,b)
            if gap<=.15:anchors[location['page']].append((at,location))
        choices={}
        for number,values in anchors.items():
            exact=[location for at,location in values if math.dist(interpolate(a,b,at),row['xyz_mm'])<=.15]
            pairs=[]
            if exact:pairs=[(location,location,0.) for location in exact]
            else:
                before=[(at,loc) for at,loc in values if at<fraction];after=[(at,loc) for at,loc in values if at>fraction]
                if not before or not after:continue
                low=max(at for at,_ in before);high=min(at for at,_ in after)
                pairs=[(left,right,(fraction-low)/(high-low)) for at,left in before if abs(at-low)<1e-8
                       for end,right in after if abs(end-high)<1e-8]
            for left,right,ratio in pairs:
                pa,pb=(left['x_mm'],left['y_mm']),(right['x_mm'],right['y_mm'])
                if left is not right and not axis_check(pages[number].plot,pa,pb):continue
                point=interpolate(pa,pb,ratio)
                refs=sorted(set(left.get('references',[])+right.get('references',[])))
                method='single-pipe-independent-terminal-interpolation' if {point_key(a),point_key(b)}<={point_key(xyz) for xyz,loc in controls if loc is left or loc is right} else 'pipe-bracketing-native-anchor-interpolation'
                location={'page':number,'x_mm':point[0],'y_mm':point[1],'method':method,'references':refs}
                choices[(number,*point_key(point))]=location
        if len(choices)==1:
            location=next(iter(choices.values()));row.update(location=location,location_status='located',location_candidates=[location])
        elif choices:row.update(location=None,location_status='ambiguous',location_candidates=list(choices.values()))
    return welds
