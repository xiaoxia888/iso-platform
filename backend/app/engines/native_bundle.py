"""Extract native ISODRAFT transfers or capture model drawings."""
import hashlib
from pathlib import Path
import re

from app.domain.models import InputError
from app.engines.diagnostics import native_diagnostics, pdms_error, read_engine_log
from app.parsers.idf import parse_idf
from app.services.bundles import pair_sheets

DETAIL_MARKER = 'PDMS_ISO_DETAIL_'
DISCONNECTED_BRANCH = re.compile(r'\(33:195\)\s+BRANCH\s+(\S+)\s+is not in the network', re.I)
DOUBLEBACK = re.compile(r'doubleback pipe', re.I)


def detail_commands(pipeline: str, options: Path, directory: Path, reference: str | None, *, branch=False, check_only=False) -> str:
    if reference is not None and not re.fullmatch(r'=\d+/\d+', reference, flags=re.ASCII):
        raise InputError('PDMS 对象引用无效，请重新读取模型树。')
    if reference is None and not re.fullmatch(r'/[-\w/!.]+', pipeline):
        raise InputError('当前管线名称不支持原生导出。')
    target = reference or pipeline
    mode = 'BRANCH' if branch else 'PIPE'
    command = 'CHECK' if check_only else 'DETAIL'
    return (f'TTFONT INIT\n$M "{options.as_posix()}"\n'
            'MARK DETAIL OFF\nMARK REVISION OFF\nMARK IGNORE ON\nREPEATABILITY OFF\n'
            f'FILE AND DXF PDF "{directory.as_posix()}/drawing" SINGLE\n'
            'FILE SET PDF NOVIEW\n'
            f'MESSAGEFILENAME "{directory.as_posix()}/isodraft-messages.txt" OVERWRITE\n'
            'HYPERPLANT ON\n'
            f'TRANSFERFILENAME "{directory.as_posix()}/drawing.idf"\n'
            f'{command} {mode} {target}\n')


def export_macro(pipeline: str, options: Path, directory: Path, *, reference: str | None = None, branch=False, check_only=False) -> str:
    return detail_commands(pipeline, options, directory, reference, branch=branch, check_only=check_only) + 'FINISH\n'


def export_batch_macro(options, targets, *, branch=False, check_only=False):
    commands = []
    for index, (row, directory) in enumerate(targets):
        commands.append(f'$P {DETAIL_MARKER}{index}\n')
        commands.append(detail_commands(row['name'], options, directory, row['ref'], branch=branch, check_only=check_only))
        # ISODRAFT can raise a native error and abort a macro even with exit code 0.
        # Its diagnostics stay in the current pipe's log when processing continues.
        commands.append('HANDLE ANY\n$P DETAIL_RETURNED_ERROR\nENDHANDLE\n')
    commands.append(f'$P {DETAIL_MARKER}END\nFINISH\n')
    return ''.join(commands)


def export_log_sections(path):
    if not path.is_file():
        return {}
    sections = re.split(rf'(?m)^{DETAIL_MARKER}(\d+|END)[ \t]*\r?$', path.read_text(encoding='utf-8'))
    return {int(marker): sections[0] + log.lstrip('\r\n')
            for marker, log in zip(sections[1::2], sections[2::2]) if marker != 'END'}


def read_transfer(directory: Path, pipeline: str, log: str, *, check_only=False):
    source = directory/'drawing.idf'
    issues = []
    missing_detail = re.findall(r'\(33:177\)\s+Cannot get DETAIL info\. on SPCOM(?:PONENT)?\s+(\S+)', log, re.I)
    disconnected = DISCONNECTED_BRANCH.findall(log)
    if missing_detail:
        issues.append('目录元件缺少 DETAIL 出图数据（33:177）：'+ '、'.join(dict.fromkeys(missing_detail)))
    if '(33:195)' in log:
        branches = '：' + '、'.join(dict.fromkeys(disconnected)) if disconnected else ''
        issues.append('支路不在连接网络中（33:195）' + branches)
    if issues:
        raise pdms_error('PDMS 原生出图不完整。'+'。'.join(issues)+'。', log)
    diagnostics = '\n'.join(line for line in log.splitlines() if not DOUBLEBACK.search(line)) if check_only else log
    warnings = native_diagnostics(diagnostics)
    # ISODRAFT can still write an IDF and report Plotted after a geometry error.
    rejected = 'DETAIL_RETURNED_ERROR' in log or re.search(r'\(33:(?:157|160)\)', log)
    if check_only and rejected:
        raise pdms_error('PDMS 未完成 IDF 数据提取。', log)
    if not check_only and (rejected or 'Plotted' not in log or pipeline not in log):
        raise pdms_error('PDMS 未完成整线出图校验，未同步管线。', log)
    if not source.is_file() or not source.stat().st_size:
        raise pdms_error('PDMS 未导出有效 IDF，未同步管线。', log)
    data = source.read_bytes()
    try:
        model = parse_idf(data)
    except InputError as error:
        raise pdms_error(str(error), log) from error
    if model.name.lstrip('/').casefold() != pipeline.lstrip('/').casefold():
        raise InputError('PDMS 导出的 IDF 不属于选中管线，未同步。')
    return source.name, data, model, warnings


def file_manifest(files):
    return [{'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in files]


def collect_transfer(directory: Path, pipeline: str, *, check_only=False):
    log = read_engine_log(directory)
    name, data, _, warnings = read_transfer(directory, pipeline, log, check_only=check_only)
    files = [(name, data)]
    return files, {'format': 'idf', 'files': file_manifest(files), 'warnings': warnings}


def collect_bundle(directory: Path, pipeline: str):
    log = read_engine_log(directory)
    name, data, model, warnings = read_transfer(directory, pipeline, log)
    if re.search(r'ERROR opening underlay plotfile|The underlay option has been switched off', log, re.I):
        raise pdms_error('原项目图框底图不可用，未同步缺少底图的图纸。', log)
    if not list(directory.glob('*.plt')) or not list(directory.glob('*.hit')):
        raise pdms_error('PDMS 未导出完整的 PLT／HIT，未同步管线。', log)
    sheets = pair_sheets(directory, model.name)
    allowed = {'.plt', '.hit', '.pdf'}
    files = [(name, data)] + [(path.name, path.read_bytes()) for path in sorted(directory.iterdir()) if path.is_file() and path.suffix.lower() in allowed]
    return files, {'format':'idf+plt+hit', 'pages':len(sheets), 'files':file_manifest(files), 'warnings':warnings}
