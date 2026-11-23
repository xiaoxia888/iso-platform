"""Distinguish verified native warnings from errors; unknown reports fail closed."""
import re

from app.domain.models import InputError

SEVERE = re.compile(r'35:10(?:19|20)|doubleback pipe|ERROR\s+\d+\s+severity\s+[2-9]|Run terminated|User defined fitting error', re.I)
PLACEMENT_ERROR = re.compile(r'\(35:(1057|1099)\)\s+ERROR\b', re.I)
PLACEMENT_REASONS = {'1057':'支架定位失败（35:1057）', '1099':'图纸注释定位失败（35:1099）'}
BALLOON = re.compile(r'\(35:1055\)\s+WARNING\s*-\s*Instrument name exceeds Balloon size\.?', re.I)
PIPE_ERROR = re.compile(r'ERROR detected in pipe\b', re.I)
DRAWINGS = re.compile(r'The following drawings\b', re.I)


def native_diagnostics(log):
    failure = 'PDMS 出图校验未通过，请查看引擎日志。'
    if SEVERE.search(log):
        raise InputError(failure)
    placement = sorted(set(PLACEMENT_ERROR.findall(log)))
    if placement:
        reasons = '、'.join(PLACEMENT_REASONS[code] for code in placement)
        raise InputError(f'PDMS {reasons}，可在引擎日志查看对应坐标。')
    lines = [line.strip() for line in log.splitlines()]
    for index, line in enumerate(lines):
        if re.search(r'ERROR detected', line, re.I) and not PIPE_ERROR.match(line):
            raise InputError(failure)
        if not PIPE_ERROR.match(line):
            continue
        warnings = []
        for following in lines[index+1:]:
            if DRAWINGS.match(following):
                break
            if following:
                if not BALLOON.fullmatch(following):
                    raise InputError(failure)
                warnings.append(following)
        else:
            raise InputError(failure)
        if not warnings:
            raise InputError(failure)
    result = []
    if any(BALLOON.fullmatch(line) for line in lines):
        result.append('PDMS 提示仪表名称超出气泡大小（35:1055），请复核仪表标注排布。')
    if re.search(r'ERROR opening underlay plotfile', log, re.I):
        if not re.search(r'The underlay option has been switched off', log, re.I):
            raise InputError(failure)
        result.append('原项目图框底图不可用，PDMS 已关闭该底图；可在项目配置中选择固定出图模板。')
    return result
