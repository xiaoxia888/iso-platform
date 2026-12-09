"""Translate IDF topology to the supplied algorithm's two-sided weld records."""
from copy import deepcopy

from app.domain.location_state import model_rows
from app.domain.models import InputError
from app.domain.weld_table import table_cells
from app.services.weld_details import enrich_welds
from app.services.weld_imports import overlay_imported_fields

TYPE_WORDS={'pipe':'管子 PIPE','elbow':'弯头 ELBOW','bend':'弯头 ELBOW','tee':'三通 TEE',
            'olet':'支管台 OLET','cap':'管帽 CAP','flange':'法兰 FLANGE','valve':'阀门 VALVE',
            'instrument':'仪表 INSTRUMENT','reducer':'异径管 REDUCER'}


def build_input(job,model,resolver,dimensions):
    # Re-enrich a copy so old saved tasks gain current physical-piece identities.
    welds=deepcopy(model_rows(job['welds']))
    enrich_welds(model,welds,resolver,dimensions)
    overlay_imported_fields(welds)
    parts={part.id:part for part in model.components}
    rows=[];locked={}
    for index,weld in enumerate(welds):
        cells=table_cells(weld);sides=weld.get('sides',[])
        if not sides:
            raise InputError(f'焊口 {weld["number"]} 缺少 IDF 元件连接信息，无法自动划分，请核对导入表或重新解析。')
        # Numeric traversal position is independent of manually edited labels.
        cells.update({'焊点编号':str(index+1),'单元号':job.get('task_id') or job['id'],'管段编号':''})
        for side_number in (1,2):
            if side_number>len(sides):
                cells[f'材料唯一码{side_number}']=f'{job["id"]}:boundary:{weld["weld_id"]}:{side_number}'
                cells[f'焊接材料{side_number}']=None
                continue
            side=sides[side_number-1];part=parts.get(side['component_id'])
            word=TYPE_WORDS.get(part.kind,'') if part else ''
            if part and part.kind=='reducer':
                word='偏心异径管 ECCENTRIC REDUCER' if part.skey.startswith('RE') else '同心异径管 CONCENTRIC REDUCER'
            cells[f'描述{side_number}']=word+' '+str(cells.get(f'描述{side_number}') or side.get('description',''))
            cells[f'材料唯一码{side_number}']=job['id']+':'+side.get('physical_key',side['component_id'])
            for column,key in (('数量','quantity'),('单位','unit')):
                cells[column+str(side_number)]=side[key]
        rows.append(cells)
        if weld.get('classification_source') in {'manual','external','imported'} and weld['classification']!='unknown':
            locked[index]='S' if weld['classification']=='shop' else 'F'
    return rows,locked
