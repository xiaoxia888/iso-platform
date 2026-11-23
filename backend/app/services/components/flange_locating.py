"""Locate gasket joints from connected flange references and native face plates."""
import math

from app.domain.geometry import projection, subtract, point_key
from app.services.locating import infer_hit_offset, component_anchor
from app.services.plot_symbols import cross, native_weld_symbols, plate_faces


class FlangeJointLocator:
    def __init__(self,model,sheets):
        self.model,self.sheets=model,sheets
        self.parts={part.id:part for part in model.components}
        self.cache={}

    def candidates(self,row):
        gasket=self.parts.get(row['target_component_id'])
        if not gasket or gasket.kind!='gasket' or len(gasket.ports)!=2:return []
        choices={}
        for key in row['component_ids']:
            flange=self.parts.get(key)
            if not flange or flange.kind!='flange' or not flange.reference:continue
            contacts=[port for port in flange.ports if any(math.dist(port,face)<.15 for face in gasket.ports)]
            if len(contacts)!=1:continue
            vector=projection(subtract(contacts[0],component_anchor(flange,self.model)),self.model.options[41])
            length=math.hypot(*vector)
            if length<.05:continue
            direction=tuple(value/length for value in vector)
            for sheet in self.sheets:
                hits=[hit for hit in sheet.hits if hit.reference==flange.reference]
                if not hits:continue
                if sheet.number not in self.cache:
                    offset,verified=infer_hit_offset(self.model,sheet,native_weld_symbols(sheet.plot))
                    self.cache[sheet.number]=(offset,verified,plate_faces(sheet.plot))
                offset,verified,plates=self.cache[sheet.number]
                if not verified:continue
                for hit in hits:
                    anchor=tuple(x+y for x,y in zip(hit.point,offset))
                    for plate in plates:
                        if abs(sum(x*y for x,y in zip(plate['axis'],direction)))<.96:continue
                        middle=tuple((x+y)/2 for x,y in zip(*plate['faces']))
                        delta=subtract(middle,anchor)
                        along=sum(x*y for x,y in zip(delta,direction))
                        if not .1<along<7 or abs(cross(delta,direction))>.3:continue
                        face=max(plate['faces'],key=lambda point:sum(x*y for x,y in zip(subtract(point,anchor),direction)))
                        identity=(sheet.number,*point_key(face,2))
                        choices[identity]={'page':sheet.number,'x_mm':face[0],'y_mm':face[1],
                            'method':'native-flange-face-IDF-HIT-PLT','references':[flange.reference],
                            'gasket_reference':gasket.reference}
        return [choices[key] for key in sorted(choices)]
