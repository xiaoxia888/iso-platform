"""Platform-owned drawing template catalog, separate from weld rules."""
from app.domain.models import InputError


TEMPLATES = {
    'source': {'id': 'source', 'name': '保留来源布局',
               'description': '沿用 IDF 的图幅、分页和图框开关；缺少的项目底图不会自动补齐。', 'version': 1},
    'standard-a2': {'id': 'standard-a2', 'name': '通用 A2 横向',
                    'description': '594 × 420 mm，标准边框、材料栏、底部图例和管线编号。', 'version': 1},
    'standard-a3': {'id': 'standard-a3', 'name': '通用 A3 横向',
                    'description': '420 × 297 mm，标准边框、材料栏、底部图例和管线编号。', 'version': 1},
}


def drawing_template(template_id):
    if template_id not in TEMPLATES:
        raise InputError('未知出图模板，请选择平台提供的模板。')
    return TEMPLATES[template_id].copy()


def template_catalog():
    return [template.copy() for template in TEMPLATES.values()]
