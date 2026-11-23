"""Capture a native ISODRAFT drawing without reconstructing its layout from IDF."""
import hashlib
from pathlib import Path
import re

from app.domain.models import InputError
from app.engines.diagnostics import native_diagnostics
from app.engines.localized_text import normalize_pdf_pages
from app.parsers.idf import parse_idf
from app.services.bundles import pair_sheets


def export_macro(pipeline: str, options: Path, directory: Path) -> str:
    if not re.fullmatch(r'/[-\w/!.]+', pipeline):
        raise InputError('当前管线名称不支持原生导出。')
    return (f'TTFONT INIT\n$M "{options.as_posix()}"\n'
            'MARK DETAIL OFF\nMARK REVISION OFF\n'
            f'FILE AND DXF PDF "{directory.as_posix()}/drawing" SINGLE\n'
            'HYPERPLANT ON\n'
            f'TRANSFERFILENAME "{directory.as_posix()}/drawing.idf"\n'
            f'DETAIL PIPE {pipeline}\nFINISH\n')


def collect_bundle(directory: Path, pipeline: str):
    source = directory/'drawing.idf'
    log_path = directory/'engine.log'
    log = log_path.read_text(encoding='utf-8') if log_path.is_file() else ''
    issues = []
    missing_detail = re.findall(r'\(33:177\)\s+Cannot get DETAIL info\. on SPCOM(?:PONENT)?\s+(\S+)', log, re.I)
    disconnected = re.findall(r'\(33:195\)\s+BRANCH\s+(\S+)\s+is not in the network', log, re.I)
    if missing_detail:
        issues.append('目录元件缺少 DETAIL 出图数据（33:177）：'+ '、'.join(dict.fromkeys(missing_detail)))
    if disconnected:
        issues.append('支路不在连接网络中（33:195）：'+ '、'.join(dict.fromkeys(disconnected)))
    if issues:
        raise InputError('PDMS 原生出图不完整，未同步。'+'；'.join(issues)+'。请在 PDMS 中复核目录及连接关系。')
    if not source.is_file() or not source.stat().st_size:
        raise InputError('PDMS 未导出有效 IDF，未同步管线。')
    if 'Plotted' not in log or pipeline not in log:
        raise InputError('PDMS 未完成原生出图，未同步管线；请检查原生出图选项、字体和图框资源。')
    warnings = native_diagnostics(log)
    if re.search(r'ERROR opening underlay plotfile|The underlay option has been switched off', log, re.I):
        raise InputError('原项目图框底图不可用，未同步缺少底图的图纸；请检查 PDMS 原生出图选项和图框路径。')
    model = parse_idf(source.read_bytes())
    if model.name.lstrip('/').casefold() != pipeline.lstrip('/').casefold():
        raise InputError('PDMS 导出的 IDF 不属于选中管线，未同步。')
    if not list(directory.glob('*.plt')) or not list(directory.glob('*.hit')):
        raise InputError('PDMS 未导出完整的 PLT／HIT，未改用单 IDF 重绘；请检查原生出图选项。')
    # Bound native PDFs are split per sheet; PLT, HIT and IDF remain byte-for-byte.
    normalize_pdf_pages(directory)
    sheets = pair_sheets(directory, model.name)
    allowed = {'.plt', '.hit', '.pdf'}
    files = [(source.name, source.read_bytes())] + [(path.name, path.read_bytes()) for path in sorted(directory.iterdir()) if path.is_file() and path.suffix.lower() in allowed]
    manifest = [{'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in files]
    return files, {'format':'idf+plt+hit', 'pages':len(sheets), 'files':manifest, 'warnings':warnings}
