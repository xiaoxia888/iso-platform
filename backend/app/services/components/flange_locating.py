"""Locate gasket joints from connected flange references and native face plates."""
import math

from app.domain.geometry import point_key, projection, segment_distance, subtract
from app.services.locating import infer_hit_offset, component_anchor
from app.services.native_joint_ports import opposite_port, weld_neck_marks, weld_necks
from app.services.native_port_geometry import unit
from app.services.plot_symbols import cross, native_weld_symbols, plate_faces


def along_axis(point, direction):
    return point[0]*direction[0] + point[1]*direction[1]


def registered_faces(plates, anchor, direction):
    for plate in plates:
        if abs(along_axis(plate['axis'], direction)) < .96:
            continue
        middle = tuple((x+y)/2 for x, y in zip(*plate['faces']))
        delta = subtract(middle, anchor)
        if .1 < along_axis(delta, direction) < 7 and abs(cross(delta, direction)) <= .3:
            yield max(plate['faces'], key=lambda point: along_axis(point, direction))


def sealing_faces_from_weld_neck(plot, plates, necks, symbols, anchor, toward_gasket):
    """An uncalibrated HIT can identify a neck if it lies on its drawn axis."""
    for base, tip, outward in necks:
        if along_axis(outward, toward_gasket) > -.985:
            continue
        gap, fraction = segment_distance(anchor, base, tip)
        if gap > .3 or not 0 < fraction < 1:
            continue
        if not any(weld_neck_marks(plot, tip, outward, symbols)):
            continue
        for plate in plates:
            if abs(along_axis(plate['axis'], toward_gasket)) < .96:
                continue
            outside, sealing = sorted(plate['faces'], key=lambda point: along_axis(point, toward_gasket))
            if math.dist(outside, base) <= .3 and along_axis(subtract(sealing, anchor), toward_gasket) > .1:
                yield sealing


class FlangeJointLocator:
    def __init__(self,model,sheets):
        self.model,self.sheets=model,sheets
        self.parts={part.id:part for part in model.components}
        self.cache={}
        self.necks={}

    def candidates(self,row):
        gasket=self.parts.get(row['target_component_id'])
        if not gasket or gasket.kind!='gasket' or len(gasket.ports)!=2:return []
        choices={}
        for key in row['component_ids']:
            flange=self.parts.get(key)
            if not flange or flange.kind!='flange' or not flange.reference:continue
            contacts=[port for port in flange.ports if any(math.dist(port,face)<.15 for face in gasket.ports)]
            if len(contacts)!=1:continue
            contact, = contacts
            view = self.model.options[41]
            direction = unit(projection(subtract(contact, component_anchor(flange, self.model)), view))
            outside = opposite_port(flange, contact) if flange.skey == 'FLWN' else None
            neck_direction = unit(projection(subtract(contact, outside), view)) if outside is not None else None
            for sheet in self.sheets:
                hits=[hit for hit in sheet.hits if hit.reference==flange.reference]
                if not hits:continue
                if sheet.number not in self.cache:
                    symbols = native_weld_symbols(sheet.plot)
                    offset, verified = infer_hit_offset(self.model, sheet, symbols)
                    self.cache[sheet.number] = offset, verified, plate_faces(sheet.plot), symbols
                offset, verified, plates, symbols = self.cache[sheet.number]
                for hit in hits:
                    anchor = tuple(x+y for x, y in zip(hit.point, offset)) if verified else hit.point
                    if verified and direction is not None:
                        faces = registered_faces(plates, anchor, direction)
                    elif neck_direction is not None:
                        if sheet.number not in self.necks:
                            self.necks[sheet.number] = list(weld_necks(sheet.plot))
                        faces = sealing_faces_from_weld_neck(sheet.plot, plates, self.necks[sheet.number],
                                                             symbols, anchor, neck_direction)
                    else:
                        continue
                    for face in faces:
                        identity=(sheet.number,*point_key(face,2))
                        choices[identity]={'page':sheet.number,'x_mm':face[0],'y_mm':face[1],
                            'method':'native-flange-face-IDF-HIT-PLT','references':[flange.reference],
                            'gasket_reference':gasket.reference}
        return [choices[key] for key in sorted(choices)]
