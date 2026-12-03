"""Distinguish verified native warnings from errors; unknown reports fail closed."""
from itertools import pairwise
import re

from app.domain.models import InputError
from app.parsers.idf import parse_idf

SEVERE = re.compile(r'35:10(?:19|20)|doubleback pipe|ERROR\s+\d+\s+severity\s+[2-9]|Run terminated|User defined fitting error', re.I)
PLACEMENT_ERROR = re.compile(r'\(35:(1057|1099)\)\s+ERROR\b', re.I)
PLACEMENT_REASONS = {'1057': 'PDMS 支架定位失败（35:1057）', '1099': 'PDMS 图纸注释定位失败（35:1099）'}
COMMENT_ERROR_POINT = re.compile(r'\(35:1099\)[ \t]+ERROR\b[^\r\n]*(?:[ \t]*[\r\n])+[ \t]*'
                                 r'-\s*Comment record co-ords are[ \t]+([+-]?\d+)[ \t]+([+-]?\d+)[ \t]+([+-]?\d+)(?=\s|$)', re.I)
BALLOON = re.compile(r'\(35:1055\)\s+WARNING\s*-\s*Instrument name exceeds Balloon size\.?', re.I)
FITTING_SHAPE = re.compile(r'\(35:1004\)\s+WARNING\s*-\s*Fitting shape not found\.?', re.I)
FITTING_KEY = re.compile(r'-\s*Record id\s*=\s*\d+\s+Key\s*=\s*"([^"\r\n]+)"', re.I)
DEFAULT_SHAPE = re.compile(r'-\s*Default shape used\.?', re.I)
TAP_DIRECTION = re.compile(r'\(35:1061\)\s+WARNING\s*-\s*No direction given for undeveloped fitting tap\.?', re.I)
TAP_DIRECTION_ASSUMED = re.compile(r'-\s*Direction assumed from co-ordinate data\.?', re.I)
PIPE_ERROR = re.compile(r'ERROR detected in pipe\b', re.I)
DRAWINGS = re.compile(r'The following drawings\b', re.I)
MESSAGE_CODE = re.compile(r'^\(\d+:\d+\)')
NATIVE_ERROR = re.compile(r'^\(\d+:\d+\)\s+(?:ERROR|FATAL)\b', re.I)
ERROR_DETAIL = re.compile(r'\b(?:error|fatal|fault|failed|cannot|unable|invalid|aborted|denied|unknown)\b|'
                          r'\bnot (?:found|in the network|be detailed)\b|错误|失败|无法', re.I)
UNDERLAY_ERROR = re.compile(r'ERROR opening underlay plotfile', re.I)


def read_engine_log(directory):
    path = directory/'engine.log'
    return path.read_text(encoding='utf-8', errors='replace') if path.is_file() else ''


def pdms_error(message, log):
    """Return native diagnostics even when their error codes are unfamiliar."""
    lines = [line.strip() for line in log.splitlines() if line.strip()]
    details = {}
    in_report = False
    for line in lines:
        if DRAWINGS.match(line) or line.casefold() == 'plotted' or line.startswith('--- '):
            in_report = False
        if PIPE_ERROR.match(line):
            in_report = True
        if in_report or ERROR_DETAIL.search(line) or SEVERE.search(line):
            details[line] = None
    if details:
        excerpt = list(details)[:12]
        if len(details) > len(excerpt):
            excerpt.append('更多报错见引擎日志。')
        return InputError('\n'.join([message, 'PDMS 原文', *excerpt]))
    if lines:
        coded = [line for line in lines if MESSAGE_CODE.match(line)]
        return InputError('\n'.join([message, 'PDMS 原生输出', *(coded or lines)[-4:]]))
    return InputError(message)


def platform_locator_failure(log, comment_error_count, source_idf, transfer):
    if not comment_error_count or source_idf is None or transfer is None:
        return False
    reported = COMMENT_ERROR_POINT.findall(log)
    if len(reported) != comment_error_count:
        return False
    try:
        source = parse_idf(source_idf)
        working = parse_idf(transfer.read_bytes())
    except (InputError, OSError):
        return False
    if source.origin_mm != working.origin_mm:
        return False
    original_points = {record.start for record in source.records if record.code == 149}
    locator_points = {anchor.start for anchor, note in pairwise(working.records)
                      if anchor.code == 149 and note.code == -73 and note.text.strip().startswith('##=')}

    # ISODRAFT reports these relative comment coordinates in whole millimetres.
    def contains(points, reported_point):
        return any(all(abs(actual - reported) <= .5 for actual, reported in zip(point, reported_point))
                   for point in points)

    return all(contains(locator_points, point) and not contains(original_points, point)
               for point in {tuple(map(int, coordinate)) for coordinate in reported})


def native_diagnostics(log, *, source_idf=None, transfer=None):
    failure = 'PDMS 出图校验未通过。'
    if SEVERE.search(log):
        geometry = []
        if re.search(r'\(35:1019\)\s+(?:ERROR\s*-\s*)?Fittings overlap which cannot be cut back', log, re.I):
            geometry.append('管件重叠且无法退让（35:1019）')
        if re.search(r'doubleback pipe', log, re.I):
            geometry.append('管段折返（DOUBLEBACK PIPE）')
        if geometry:
            raise pdms_error(f'PDMS 报告{"、".join(geometry)}。', log)
        raise pdms_error(failure, log)
    placement = PLACEMENT_ERROR.findall(log)
    if placement:
        reasons = PLACEMENT_REASONS.copy()
        if platform_locator_failure(log, placement.count('1099'), source_idf, transfer):
            reasons['1099'] = '平台定位标记放置失败（35:1099）'
        raise pdms_error('、'.join(reasons[code] for code in sorted(set(placement))) + '。', log)
    lines = [line.strip() for line in log.splitlines()]
    shape_keys = set()
    inferred_tap_direction = False
    for index, line in enumerate(lines):
        if ((NATIVE_ERROR.match(line) and not UNDERLAY_ERROR.search(line))
                or (re.search(r'ERROR detected', line, re.I) and not PIPE_ERROR.match(line))):
            raise pdms_error(failure, log)
        if not PIPE_ERROR.match(line):
            continue
        block = []
        for following in lines[index+1:]:
            if DRAWINGS.match(following):
                break
            if following:
                block.append(following)
        else:
            raise pdms_error(failure, log)
        if not block:
            raise pdms_error(failure, log)
        while block:
            warning = block.pop(0)
            if BALLOON.fullmatch(warning):
                continue
            if FITTING_SHAPE.fullmatch(warning) and len(block) >= 2:
                key = FITTING_KEY.fullmatch(block[0])
                if key and DEFAULT_SHAPE.fullmatch(block[1]):
                    shape_keys.add(key[1].strip())
                    del block[:2]
                    continue
            if TAP_DIRECTION.fullmatch(warning) and block and TAP_DIRECTION_ASSUMED.fullmatch(block[0]):
                inferred_tap_direction = True
                block.pop(0)
                continue
            raise pdms_error(failure, log)
    result = []
    if any(BALLOON.fullmatch(line) for line in lines):
        result.append('PDMS 提示仪表名称超出气泡大小（35:1055），请复核仪表标注排布。')
    if shape_keys:
        result.append(f'PDMS 未加载管件符号（35:1004），已采用引擎默认符号。请复核 {"、".join(sorted(shape_keys))}。')
    if inferred_tap_direction:
        result.append('PDMS 根据坐标推定了支管开孔方向（35:1061），请复核图上的开孔方向。')
    if UNDERLAY_ERROR.search(log):
        if not re.search(r'The underlay option has been switched off', log, re.I):
            raise pdms_error(failure, log)
        result.append('原项目图框底图不可用，PDMS 已关闭该底图；可在项目配置中选择固定出图模板。')
    return result
