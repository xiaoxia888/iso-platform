"""Native IDF -> paired PLT/HIT, preserving the supplied transfer options."""
from __future__ import annotations

import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time

from app.domain.models import InputError
from app.engines.batch import append_engine_messages, copy_redacted_output, run_batch
from app.engines.e3d import prepare_ascii_transfer, text_records
from app.engines.localized_text import normalize_pdf_pages, restore_unicode
from app.engines.templates import apply_template
from app.engines.pipe_cuts import embed_pipe_cuts, restore_original_ids
from app.engines.idf_format import (MATERIAL_CODE_WIDTH_WORD, arrange_pipe_start_supports, longest_material_code,
                                   material_code_column_width, normalize_transfer_fields, normalize_working_geometry,
                                   oversized_material_code_records)
from app.engines.iso_options import isolated_options
from app.engines.diagnostics import native_diagnostics, pdms_error
from app.engines.component_locators import component_locators
from app.engines.workspace import engine_workspace_root
from app.parsers.idf import parse_idf
from app.parsers.idf_fields import REPORT_FILE_RECORDS
from app.services.bundles import pair_sheets


def validate_install(path):
    if os.name != 'nt':
        raise InputError('IDF 还原引擎需要 Windows；配套文件模式不依赖 PDMS。')
    install = Path(path).resolve()
    if not (install/'pdms.bat').is_file():
        raise InputError('PDMS 安装目录中找不到 pdms.bat。')
    if not str(install).isascii() or re.search(r'[\r\n"&|<>^%!$]', str(install)):
        raise InputError('PDMS 引擎路径必须使用不含宏特殊字符的英文路径。')
    return install


def validate_connection(settings):
    install = validate_install(settings.get('install', ''))
    for key in ('project', 'user'):
        if not re.fullmatch(r'[A-Za-z0-9_-]+', settings.get(key, '')):
            raise InputError(f'PDMS {key} 格式无效。')
    if not re.fullmatch(r'/?[A-Za-z0-9_/-]+', settings.get('mdb', '')):
        raise InputError('PDMS MDB 格式无效。')
    return install


def validate_settings(settings):
    install = validate_connection(settings)
    options = Path(settings.get('options') or install.parent/'Data12.1.SP4/pdmsui/DFLTS/std/basic.met')
    if not options.is_file():
        raise InputError('找不到 ISODRAFT 出图配置，请指定 options 文件。')
    if not str(options).isascii() or re.search(r'[\r\n"&|<>^%!$]', str(options)):
        raise InputError('PDMS 引擎路径必须使用不含宏特殊字符的英文路径。')
    return install, options


def test_connection(settings, password):
    """Require ISODRAFT to execute a macro after opening the chosen MDB."""
    install = validate_connection(settings)
    marker = 'PDMS_ISO_CONNECTION_OK'
    with TemporaryDirectory(prefix='pdms_login_', dir=engine_workspace_root()) as temporary:
        directory = Path(temporary)
        macro = directory/'connection.mac'
        macro.write_text(f'$P {marker}\nFINISH\n', encoding='ascii')
        messages = directory/'scratch'/'mess'
        try:
            code, _ = run_batch(install, 'IsoDraft', settings, password, macro, directory)
        except InputError as error:
            raise pdms_error(str(error), append_engine_messages(directory, password, messages)) from error
        log = append_engine_messages(directory, password, messages)
        if code or marker not in {line.strip() for line in log.splitlines()}:
            raise pdms_error('PDMS 连接未通过，请核对工程、MDB、用户、密码和 ISODRAFT 许可证。', log)


def replace_text_record(lines, code, text):
    replacement = [row.encode('ascii') for row in text_records(code, text)]
    start = next((index for index, line in enumerate(lines[10:], 10) if line[:5].strip() == str(code).encode()), None)
    if start is None:
        raise InputError(f'源 IDF 缺少引擎资源记录 {code}，当前不能安全重定向。')
    end = start+1
    while end < len(lines) and lines[end][:5].strip() == b'-1':
        end += 1
    lines[start:end] = replacement


def reflow_material_code_records(lines, records):
    """ISODRAFT reads only the first 13 bytes of each physical code record."""
    oversized = list(oversized_material_code_records(lines, records))
    for record, physical in reversed(oversized):
        lines[physical] = [row.encode('ascii') for row in text_records(-20, record.text.strip())]
    return bool(oversized)


def prepare_transfer(data, install, directory, audit=None, welds=(), template_id='source', *,
                     preserve_native=False, locator_probe=False, suppress_weld_numbers=False,
                     fit_material_code_column=True):
    if not str(directory).isascii() or re.search(r'[\r\n"&|<>^%!$]', str(directory)):
        raise InputError('PDMS 临时目录必须使用英文路径，请设置 PDMS_ISO_ENGINE_ROOT。')
    data, model, translated, cuts = embed_pipe_cuts(data, parse_idf(data), welds)
    if not preserve_native:
        data = normalize_transfer_fields(data, model)
    (directory/'drawing-model.idf').write_bytes(data)
    adaptation = {}
    if not preserve_native or locator_probe:
        data, adaptation = prepare_ascii_transfer(data, model, translated,
                             ensure_weld_locators=bool(translated), preserve_native_text=preserve_native)
        if not preserve_native:
            data, component_audit = component_locators(data, model, cuts.get('_component_origins'))
            adaptation.update(component_audit)
    restore_original_ids(adaptation, cuts)
    for cut in cuts['embedded_cuts']:
        adaptation.setdefault('weld_references', {})[cut['weld_id']] = cut['reference']
    data, template_audit = apply_template(data, template_id)
    if audit is not None:
        audit.update(adaptation)
        audit.update(template_audit)
    geometry_audit = {}
    if not preserve_native:
        data, geometry_audit = normalize_working_geometry(data)
    transfer_model = parse_idf(data)
    lines = data.removeprefix(b'\xef\xbb\xbf').splitlines()
    reflowed = fit_material_code_column and reflow_material_code_records(lines, transfer_model.records)
    if not preserve_native:
        if reflowed:
            transfer_model = parse_idf(b'\r\n'.join(lines))
        lines = arrange_pipe_start_supports(lines, transfer_model)
    # PROCESS TRANSFERFILE restores the file's output switches, overriding the
    # macro's FILE/HYPERPLANT commands. CHECK exports can have both disabled.
    effective_options = transfer_model.options.copy()
    effective_options[70], effective_options[73] = 17, 1
    if fit_material_code_column:
        longest = longest_material_code(transfer_model.materials)
        if longest > material_code_column_width(effective_options):
            effective_options[MATERIAL_CODE_WIDTH_WORD] = longest
        if audit is not None:
            audit['material_code_column_width'] = material_code_column_width(effective_options)
            if reflowed:
                audit['material_code_records_reflowed'] = True
    if suppress_weld_numbers:
        # The saved WELDNUMBERS word also takes effect during PROCESS.
        effective_options[52] = 0
    lines[:10] = [''.join(f'{value:8d}' for value in effective_options[i:i+14]).encode('ascii') for i in range(0, 140, 14)]
    if audit is not None:
        audit.update(effective_options=effective_options, **geometry_audit)
    replace_text_record(lines, -102, '/'+(directory/'drawing').as_posix())
    replace_text_record(lines, -105, '/'+(directory/'messages.txt').as_posix())
    # PROCESS also restores report destinations saved on the exporting machine.
    report_codes = {record.code for record in transfer_model.records
                    if record.code in REPORT_FILE_RECORDS and record.text.strip()}
    for code in report_codes:
        replace_text_record(lines, code, '/'+(directory/REPORT_FILE_RECORDS[code]).as_posix())
    if not preserve_native:
        replace_text_record(lines, -103, '/'+(install/'isdsymbol.txt').as_posix())
        font = '/Arial Unicode MS' if adaptation.get('localized_protocol') else '/'+(install/'f0890111901').as_posix()
        replace_text_record(lines, -119, font)
    destination = directory/'transfer.idf'
    destination.write_bytes(b'\r\n'.join(lines)+b'\r\n')
    return destination


def transfer_failure_message(data, log):
    if '(33:485)' in log:
        try:
            exporter = parse_idf(data).exporter
        except InputError:
            exporter = ''
        if exporter.startswith('AVEVA E3D'):
            return ('PDMS 未能读取转换后的 E3D IDF，请检查引擎日志中的格式错误。'
                    '已有 PLT／HIT 时也可使用配套文件模式。')
    return 'PDMS 未确认目标管线成功出图，请查看脱敏引擎日志。'


def restore_idf(data, pipeline, settings, password, directory, progress=lambda *_: None, welds=(), template_id='source', *,
                source_options=None, locator_probe=False, check_cancel=None, suppress_weld_numbers=False,
                allow_empty_hits=False, fit_material_code_column=True):
    preserve_native = source_options is not None
    if preserve_native:
        install = validate_connection(settings)
        options = directory/'options.met'
        template_id = 'source'
    else:
        install, options = validate_settings(settings)
    directory.mkdir(parents=True, exist_ok=False)
    if preserve_native:
        options.write_bytes(isolated_options(source_options))
    scratch = directory/'scratch'
    adaptation = {}
    transfer = prepare_transfer(data, install, directory, adaptation, welds, template_id,
                                preserve_native=preserve_native, locator_probe=locator_probe,
                                suppress_weld_numbers=suppress_weld_numbers,
                                fit_material_code_column=fit_material_code_column)
    macro = directory/'render.mac'
    initialize = 'TTFONT INIT\n' if preserve_native else ''
    weld_commands = 'WELDNUMBERS OFF\nWELDID OFF\n' if suppress_weld_numbers else ''
    macro.write_text(f'{initialize}$M "{options.as_posix()}"\n{weld_commands}'
                     f'FILE AND DXF PDF "{(directory/"drawing").as_posix()}" SINGLE\n'
                     'HYPERPLANT ON\n'
                     f'PROCESS TRANSFERFILE "{transfer.as_posix()}"\nFINISH\n', encoding='ascii')
    started = time.monotonic()
    message_files = (directory/'messages.txt', scratch/'mess')
    try:
        options = {'check_cancel': check_cancel} if check_cancel is not None else {}
        exit_code, _ = run_batch(install, 'IsoDraft', settings, password, macro, directory, progress, **options)
    except InputError as error:
        raise pdms_error(str(error), append_engine_messages(directory, password, *message_files)) from error
    text = append_engine_messages(directory, password, *message_files)
    if exit_code or 'Plotted' not in text or pipeline not in text:
        raise pdms_error(transfer_failure_message(data, text), text)
    warnings = native_diagnostics(text, source_idf=data, transfer=transfer)
    if preserve_native and re.search(r'ERROR opening underlay plotfile|The underlay option has been switched off', text, re.I):
        raise pdms_error('原项目图框底图不可用，未生成图纸。', text)
    normalize_pdf_pages(directory)
    if adaptation.get('localized_labels'):
        adaptation['localized_occurrences'] = restore_unicode(directory, adaptation['localized_labels'])
    sheets = pair_sheets(directory, pipeline)
    if not allow_empty_hits and not any(sheet.hits for sheet in sheets):
        raise pdms_error('PDMS 未生成有效 HIT 定位记录，请核对 HYPERPLANT 设置。', text)
    return sheets, {'seconds': round(time.monotonic()-started, 3), 'pages': len(sheets),
                    'engine': 'PDMS ISODRAFT', 'input_options': 'layout and bore units preserved; paired output enabled', 'warnings': warnings, **adaptation}
