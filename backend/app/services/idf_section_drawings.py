"""Render independent IDF networks and publish their sheets as one pipeline."""
from contextlib import ExitStack
from dataclasses import replace
import shutil

import pymupdf

from app.domain.models import InputError
from app.engines.diagnostics import read_engine_log
from app.engines.pipe_cuts import CUT_PROTOCOL, cut_signature, pipe_cut_rows
from app.services.bundles import sheet_files
from app.services.components.locating import locate_objects
from app.services.drawing_delivery import pdf_page_bytes
from app.services.idf_sections import row_sections, section_owners, split_transfers, transfer_welds
from app.services.locating import locate_welds
from app.services.native_axis_anchors import support_controls


def append_sheets(source, destination, pipeline, pages, section):
    documents = {}
    with ExitStack() as stack:
        for files in sheet_files(source, pipeline):
            number = len(pages) + 1
            stem = f'drawing{number:03d}'
            shutil.copy2(files.plot, destination / f'{stem}.plt')
            shutil.copy2(files.hit, destination / f'{stem}.hit')
            if files.pdf:
                if files.pdf not in documents:
                    documents[files.pdf] = stack.enter_context(pymupdf.open(files.pdf))
                pdf = pdf_page_bytes(documents[files.pdf], files.pdf_page)
                (destination / f'{stem}.pdf').write_bytes(pdf)
            pages[str(number)] = section


def restore_sections(data, model, job, engine, settings, password, directory, options):
    sections = job['idf_sections']
    transfers = split_transfers(data, model, sections)
    welds = row_sections(job['welds'], model, sections)
    annotated_parts = {row['target_component_id'] for row in job.get('component_objects', ()) if row.get('enabled')}
    directory.mkdir(parents=True, exist_ok=False)
    pages = {}
    combined = {'section_pages': pages, 'section_locators': {}, 'cut_protocol': CUT_PROTOCOL,
                'cut_signature': cut_signature(job['welds']), 'embedded_cuts': []}
    for number, (transfer, rows) in enumerate(zip(transfers, welds, strict=True), 1):
        native = directory / f'section-{number}'
        translated = list(transfer_welds(rows, transfer.part_ids))
        section_options = dict(options)
        if not rows and not annotated_parts.intersection(transfer.part_ids):
            # Straight pipe with open ends needs no annotation anchors.
            section_options['allow_empty_hits'] = True
        try:
            _, audit = engine(transfer.data, job['name'], settings, password, native,
                              welds=translated, **section_options)
            if pipe_cut_rows(rows) and audit.get('cut_signature') != cut_signature(rows):
                raise InputError('分段焊口与临时 IDF 不一致。')
            append_sheets(native, directory, job['name'], pages, number)
        except InputError as error:
            raise InputError(f'连通段 {number} 出图失败。{error}') from error
        finally:
            log = read_engine_log(native)
            if log:
                with (directory / 'engine.log').open('a', encoding='utf-8') as output:
                    output.write(f'\n--- 连通段 {number} ---\n{log}\n')

        original = {part: key for key, part in transfer.part_ids.items()}
        for key in ('references', 'component_references'):
            combined.setdefault(key, {}).update({original[part]: reference
                for part, reference in audit.get(key, {}).items() if part in original})
        combined['section_locators'][str(number)] = audit.get('locators', {})
        combined.setdefault('weld_references', {}).update(audit.get('weld_references', {}))
        for key in ('warnings', 'unanchored_welds', 'embedded_cuts'):
            combined.setdefault(key, []).extend(audit.get(key, ()))
        owners = {key: dict(value, component_id=original.get(value['component_id'], ''))
                  for key, value in audit.get('weld_locator_owners', {}).items()}
        combined.setdefault('weld_locator_owners', {}).update(owners)
        for key in ('engine', 'input_options', 'effective_options', 'material_code_column_width', 'material_code_records_reflowed',
                    'component_locator_protocol', 'weld_locator_protocol'):
            if key in audit:
                combined.setdefault(key, audit[key])
    combined['warnings'] = list(dict.fromkeys(combined['warnings']))
    combined['pages'] = len(pages)
    return combined


def locate_sections(model, sheets, welds, objects, sections, audit):
    owners = section_owners(sections)
    weld_groups = row_sections(welds, model, sections)
    for index, (members, rows) in enumerate(zip(sections, weld_groups, strict=True)):
        parts = set(members)
        locators = audit.get('section_locators', {}).get(str(index + 1), {})
        local = replace(model, components=[part for part in model.components if part.id in parts],
                        locators=model.locators | locators)
        local_sheets = [sheet for sheet in sheets if audit['section_pages'].get(str(sheet.number)) == index + 1]
        support_points = support_controls(local, local_sheets)
        locate_welds(local, local_sheets, rows, audit.get('weld_references'), support_points=support_points)
        local_objects = [row for row in objects if owners.get(row['target_component_id']) == index]
        locate_objects(local, local_sheets, local_objects, audit, support_points=support_points)
