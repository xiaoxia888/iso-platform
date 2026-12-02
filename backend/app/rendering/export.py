from __future__ import annotations

import csv
from collections import Counter
import html
import json
from pathlib import Path

import pymupdf

from app.rendering.layout import place_labels
from app.rendering.fonts import LABEL_SIZE_MM, label_font, label_metrics
from app.rendering.native_pdf import draw_pdf_base, svg_pdf_base
from app.rendering.plt_edits import pdf_edit_overlay, svg_edit_overlay
from app.rendering.plt_pdf import draw_plt_base
from app.domain.weld_table import FIELDS, counted_welds, is_cross_line_supplement, table_cells
from app.domain.location_state import effective_location_status,location_notes
from app.rendering.label_geometry import diamond
from app.rendering.workbook import table_workbook
from app.services.components.tables import export_tables

PT = 72/25.4
CUT_DRAWING_DRAFT = '切管图待复核'


def weld_export_rows(jobs):
    """Keep material references on each row and write one quantity per physical piece."""
    rows, quantities = [], {}
    for job_id, weld in counted_welds(jobs):
        cells = table_cells(weld)
        imported = weld.get('imported_cells') or {}
        for index, side in enumerate(weld.get('sides', ())[:2], 1):
            if side.get('job_id') and side.get('pipeline'):
                continue
            physical = side.get('physical_key')
            if not physical and side.get('unit') == '个':
                physical = side.get('component_id')
            column = f'数量{index}'
            if not physical or cells[column] == '':
                continue
            key = job_id, physical
            from_import = imported.get(column, '') != ''
            previous = quantities.get(key)
            if previous is None or (from_import and not previous[2]):
                if previous is not None:
                    previous_cells, previous_column, _ = previous
                    previous_cells[previous_column] = ''
                quantities[key] = cells, column, from_import
            else:
                cells[column] = ''
        rows.append((weld, cells))
    return rows


def write_weld_csv(stream, jobs):
    rows = weld_export_rows(jobs)
    writer = csv.writer(stream)
    writer.writerow(FIELDS)
    writer.writerows([cells[name] for name in FIELDS] for _, cells in rows)
    return len(rows)


def write_weld_table(path: Path, welds):
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        write_weld_csv(stream, [{'id': '', 'welds': welds}])


def weld_workbook(jobs):
    headers = [*FIELDS[:3], '接口类型', '相邻管线号', *FIELDS[3:]]
    widths = {'管线号': 35, '相邻管线号': 35, '描述1': 54, '描述2': 54}
    widths.update(dict.fromkeys(('元件1坐标', '元件2坐标', '焊点位置'), 30))
    supplement_label = '跨线补焊'

    def values():
        for weld, cells in weld_export_rows(jobs):
            cells.update({'接口类型': supplement_label if is_cross_line_supplement(weld) else '',
                          '相邻管线号': weld.get('other_pipeline') or ''})
            yield [cells[name] for name in headers]

    type_column = headers.index('接口类型')
    return table_workbook('焊口表', headers, [widths.get(name, 16) for name in headers], values(),
                          highlight=lambda row: row[type_column] == supplement_label)


def svg_document(sheet, placements=(), *, draft=False):
    plot = sheet.plot
    paths = []
    if not sheet.base_pdf:
        for points in plot.paths:
            points_text = ' '.join(f'{x:.2f},{plot.height_mm-y:.2f}' for x, y in points)
            paths.append(f'<polyline points="{points_text}"/>')
    leaders, labels = [], []
    for placement in placements:
        if placement.get('error'):
            continue
        cx, cy = placement['center']
        left, bottom, right, top = placement['box']
        (x, y), (end_x, end_y) = placement['leader']
        leaders.append(f'<path d="M{x},{plot.height_mm-y} L{end_x},{plot.height_mm-end_y}" fill="none" stroke="#d12c35" stroke-width="0.24"/>')
        if placement.get('shape')=='diamond':
            points=' '.join(f'{x},{plot.height_mm-y}' for x,y in diamond((cx,cy),placement['box']))
            border=f'<polygon data-label-shape="diamond" points="{points}" fill="white" stroke="#d12c35" stroke-width="0.24"/>'
        elif placement.get('shape') == 'rectangle':
            border = (f'<rect data-label-shape="rectangle" x="{left}" y="{plot.height_mm-top}" '
                      f'width="{right-left}" height="{top-bottom}" fill="white" stroke="#d12c35" stroke-width="0.24"/>')
        else:
            border=f'<ellipse cx="{cx}" cy="{plot.height_mm-cy}" rx="{(right-left)/2}" ry="{(top-bottom)/2}" fill="white" stroke="#d12c35" stroke-width="0.24"/>'
        labels.append(border+f'<text x="{cx}" y="{plot.height_mm-cy+1.15}" text-anchor="middle" font-size="3.5" fill="#d12c35" font-family="sans-serif">{html.escape(placement["number"])}</text>')
    review_label = (f'<text x="{plot.width_mm/2}" y="5" text-anchor="middle" font-size="3" fill="#d12c35">'
                    f'{CUT_DRAWING_DRAFT}</text>') if draft else ''
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {plot.width_mm} {plot.height_mm}" width="{plot.width_mm}mm" height="{plot.height_mm}mm">'
            '<rect width="100%" height="100%" fill="white"/>'
            '<g fill="none" stroke="#111827" stroke-width="0.09" stroke-linecap="round" stroke-linejoin="round">'
            + ''.join(paths)+'</g>'+(svg_pdf_base(sheet) if sheet.base_pdf else '')
            +(svg_edit_overlay(sheet) if sheet.base_pdf and sheet.plot_patch else '')
            +''.join(leaders)+''.join(labels)+review_label+'</svg>')


def draw_weld_labels(page, sheet, placements):
    red = (.82, .17, .21)
    shape = page.new_shape()
    for placement in placements:
        if placement.get('error'):
            continue
        (x, y), (end_x, end_y) = placement['leader']
        shape.draw_line((x*PT, (sheet.plot.height_mm-y)*PT), (end_x*PT, (sheet.plot.height_mm-end_y)*PT))
        shape.finish(color=red, width=.24*PT, closePath=False)
    for placement in placements:
        if placement.get('error'):
            continue
        cx, cy = placement['center']
        left, bottom, right, top = placement['box']
        rectangle = pymupdf.Rect(left*PT, (sheet.plot.height_mm-top)*PT, right*PT, (sheet.plot.height_mm-bottom)*PT)
        if placement.get('shape')=='diamond':
            points=[pymupdf.Point(x*PT,(sheet.plot.height_mm-y)*PT) for x,y in diamond((cx,cy),placement['box'])]
            shape.draw_polyline(points)
        elif placement.get('shape') == 'rectangle':
            shape.draw_rect(rectangle)
        else:
            shape.draw_oval(rectangle)
        shape.finish(color=red, fill=(1, 1, 1), width=.24*PT, closePath=True)
        font_name, _ = label_metrics(placement['number'])
        text_width = label_font(placement['number'].isascii()).text_length(placement['number'], fontsize=LABEL_SIZE_MM*PT)
        shape.insert_text((cx*PT-text_width/2, (sheet.plot.height_mm-cy)*PT+LABEL_SIZE_MM*PT*.35),
                          placement['number'], fontname=font_name, fontsize=LABEL_SIZE_MM*PT, color=red)
    shape.commit()


def render_drawings(sheets, welds, output: Path, snapshot):
    output.mkdir(parents=True, exist_ok=False)
    business_welds=welds
    components=snapshot.get('component_objects',[])
    component_rows=[dict(row,weld_id='component:'+row['object_id'],classification='unknown') for row in components if row.get('enabled')]
    welds=[*welds,*component_rows]
    identity={row['weld_id']:{'object_type':row.get('object_type','weld'),'object_id':row.get('object_id',row['weld_id'])} for row in welds}
    document = pymupdf.open()
    audit = []
    draft = bool(snapshot.get('cut_drawing_review'))
    for sheet in sheets:
        placements = place_labels(sheet, welds)
        page_audit = {'page': sheet.number, 'width_mm': sheet.plot.width_mm, 'height_mm': sheet.plot.height_mm,
                      'layout_version': 6, 'placements': placements}
        audit.append(page_audit)
        page = document.new_page(width=sheet.plot.width_mm*PT, height=sheet.plot.height_mm*PT)
        if sheet.base_pdf:
            draw_pdf_base(page, sheet)
            if sheet.plot_patch:
                pdf_edit_overlay(page, sheet)
        else:
            draw_plt_base(page, sheet.plot)
        red = (.82, .17, .21)
        if draft:
            font_name, _ = label_metrics(CUT_DRAWING_DRAFT)
            width = label_font(False).text_length(CUT_DRAWING_DRAFT, fontsize=3*PT)
            page.insert_text(((page.rect.width-width)/2, 5*PT), CUT_DRAWING_DRAFT,
                             fontname=font_name, fontsize=3*PT, color=red)
        page_audit['base_text_spans'] = len(page.get_texttrace()) if sheet.base_pdf or draft else 0
        draw_weld_labels(page, sheet, placements)
        (output/f'page-{sheet.number}.svg').write_text(svg_document(sheet, placements, draft=draft), encoding='utf-8')
    document.set_metadata({'title': snapshot['pipeline'], 'subject': CUT_DRAWING_DRAFT if draft else '管道焊口标注图'})
    document.save(output/'drawing.pdf', deflate=True, garbage=4)
    document.close()
    with pymupdf.open(output/'drawing.pdf') as check:
        for page, page_audit in zip(check, audit):
            expected = Counter(item['number'] for item in page_audit['placements'] if not item.get('error'))
            actual = Counter(''.join(chr(char[0]) for char in span['chars']).strip()
                             for span in page.get_texttrace()[page_audit['base_text_spans']:])
            if actual != expected:
                raise ValueError('PDF 中的实际焊口编号与本次焊口表不一致，结果未发布。')
    write_weld_table(output/'welds.csv', business_welds)
    (output/'welds.json').write_text(json.dumps(business_welds, ensure_ascii=False, indent=2), encoding='utf-8')
    component_files=export_tables(output,components)
    (output/'components.json').write_text(json.dumps(components,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'snapshot.json').write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding='utf-8')
    (output/'layout.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding='utf-8')
    issues = [{'weld_id': row['weld_id'], 'number': row['number'], 'reason': effective_location_status(row), 'notes': location_notes(row)}
              for row in welds if row.get('number') and (effective_location_status(row) not in {'located', 'manual'} or location_notes(row))]
    issues.extend({'weld_id': item['weld_id'], 'number': item['number'], 'reason': item.get('error') or '编号框与图面内容重叠，需复核。'}
                  for page_audit in audit for item in page_audit['placements'] if item.get('error') or item.get('overlap'))
    (output/'issues.json').write_text(json.dumps(issues, ensure_ascii=False, indent=2), encoding='utf-8')
    rendered_ids=list(dict.fromkeys(item['weld_id'] for page in audit for item in page['placements'] if not item.get('error')))
    rendered_objects=[identity[key] for key in rendered_ids]
    rendered_weld_ids=[row['object_id'] for row in rendered_objects if row['object_type']=='weld']
    annotation_issues=[]
    for page in audit:
        for item in page['placements']:
            if item.get('error'):
                annotation_issues.append({'weld_id':item['weld_id'],'code':'label_failed','reason':item['error']})
            elif item.get('overlap'):
                annotation_issues.append({'weld_id':item['weld_id'],'code':'layout_review',
                                         'reason':'编号框与图面内容重叠，请查看图纸复核。'})
    for issue in annotation_issues:issue.update(identity[issue['weld_id']])
    return {'pages': len(sheets), 'annotated': len(rendered_weld_ids),
            'rendered_weld_ids':rendered_weld_ids,'annotation_issues':annotation_issues,'rendered_objects':rendered_objects,
            'component_annotations':len(rendered_ids)-len(rendered_weld_ids),'total_annotated':len(rendered_ids),
            'unresolved': sum(bool(row.get('number')) and not row['location'] for row in business_welds),
            'component_unresolved':sum(not row['location'] for row in component_rows),'issues': len(issues),
            'files': ['drawing.pdf', 'welds.csv', 'welds.json', 'snapshot.json', 'layout.json', 'issues.json', 'components.json',*component_files]
                     + [f'page-{sheet.number}.svg' for sheet in sheets]}
