"""Match actual object anchors by native references; never nearest-symbol guessing."""
from collections import defaultdict
from .tables import refresh_cells
from .flange_locating import FlangeJointLocator
from .support_locating import SupportLocator

SUPPORT_MISMATCH = '支架 HIT 与 PLT 的管轴或支架图元不一致，未找到可靠落点。'


def locate_objects(model,sheets,rows,audit=None,*,support_points=None):
    audit=audit or {};index=defaultdict(set)
    for sheet in sheets:
        for hit in sheet.hits:index[hit.reference].add((sheet.number,*hit.point))
    parts={p.id:p for p in model.components}
    flange_locator=FlangeJointLocator(model,sheets)
    support_locator = None
    for row in rows:
        if row.get('location_status')=='manual' or row.get('xyz_mm') is None:
            refresh_cells(row)
            continue
        refs=[]
        ids=row['component_ids'] if row['object_type']=='support' else [row['target_component_id']]
        for key in ids:
            native=audit.get('component_references',{}).get(key)
            if native:refs.append(native)
        points={p for ref in refs for p in index.get(ref,())}
        generated = bool(points)
        if not points:
            refs=[parts[key].reference for key in ids if key in parts and parts[key].reference]
            points={p for ref in refs for p in index.get(ref,())}
        candidates=[{'page':p,'x_mm':x,'y_mm':y,'method':'native-component-HIT','references':refs} for p,x,y in sorted(points)]
        if not candidates and row['object_type']=='flange':candidates=flange_locator.candidates(row)
        if candidates and row['object_type'] == 'support' and not generated:
            if support_locator is None:
                support_locator = SupportLocator(model, sheets, support_points)
            candidates = support_locator.candidates(row, candidates)
            notes = row.setdefault('review_notes', [])
            if not candidates and SUPPORT_MISMATCH not in notes:
                notes.append(SUPPORT_MISMATCH)
            elif candidates and SUPPORT_MISMATCH in notes:
                notes.remove(SUPPORT_MISMATCH)
        row['location_candidates']=candidates
        row['location']=candidates[0] if len(candidates)==1 else None
        row['location_status']='located' if len(candidates)==1 else 'ambiguous' if candidates else 'unresolved'
        refresh_cells(row)
    return rows
