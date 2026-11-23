"""Publish component-anchor HIT markers independently of weld markers."""
from app.domain.models import InputError
from app.engines.e3d import locator_records,reference_point
from app.parsers.idf import parse_idf
from app.parsers.text import decode_text

PROTOCOL='component-context-v1'


def component_locators(data,source_model,origins=None):
    current=parse_idf(data);origins=origins or {}
    if len(current.components)!=len(source_model.components):
        raise InputError('元件定位适配前后几何数量不一致，未提交给引擎。')
    targets={};references={}
    for original,part in zip(source_model.components,current.components):
        if part.kind!=original.kind or part.ports!=original.ports:
            raise InputError('元件定位适配前后几何不一致，未提交给引擎。')
        if part.kind not in {'valve','flange','gasket','support'}:continue
        key=origins.get(original.id,original.id);reference='COMPONENT_'+key
        references[key]=reference
        targets[part.line]=(part,reference,reference_point(original,source_model.origin_mm))
    lines=decode_text(data).splitlines();rows=lines[:10];context=None;emitted=set()
    def emit(entry):
        if entry[1] in emitted:return
        emitted.add(entry[1]);rows.extend(locator_records(entry[1],entry[2],current.origin_mm,'component anchor'))
    for record in current.records:
        if record.code>=0:
            rows.append(lines[record.line-1])
            if record.line in targets:
                context=targets[record.line]
                if not context[0].reference:emit(context)
            elif record.line in {p.line for p in current.components}:context=None
        else:
            from app.engines.e3d import text_records
            rows.extend(text_records(record.code,record.text))
            if record.code==-39 and context and record.text.strip().lstrip('=')==context[0].reference:emit(context)
    return ('\r\n'.join(rows)+'\r\n').encode('gb18030'),{'component_locator_protocol':PROTOCOL,'component_references':references}
