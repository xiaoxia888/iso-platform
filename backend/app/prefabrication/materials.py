import pandas as pd
import re
import numpy as np
from itertools import count
from itertools import product
from collections import defaultdict
from string import ascii_uppercase
from itertools import count
OUTPUT_RULE_ANALYSIS_FILES = False
MATERIAL_DESCRIPTION_PATTERNS = {'pipe': '管子|钢管|直管|\\bPIPES?\\b|(?=.*\\bSMLS\\b)(?=.*\\b(?:BE|PE)\\b)(?=.*HG/T20553)', 'elbow': '弯头|\\bELB(?:OW)?\\b|\\bE(?:45|90)\\b', 'flange': '法兰|\\bFLANGE\\b|\\bFLG\\b|\\bWN\\b', 'tee': '三通|\\bTEE\\b|\\bEQ\\s*TE\\b|\\bRED\\s*TE\\b', 'branch_outlet': '管台|管接台|支管台|支管座|管箍|\\bHALF\\s*COUPLING\\b|\\bWELDOLET\\b|\\bSOCKOLET\\b|\\bHALF\\s*COUP\\b|\\bRED\\s*COUP\\b|\\bOLET\\b', 'cap': '管帽|\\bCAP\\b', 'valve': '阀|\\bVALVE\\b', 'instrument': '仪表|表|计|\\bINSTRUMENT\\b', 'eccentric_reducer': '偏心异径|ECC\\.\\s*REDUCER|ECC\\s+REDUCER|RED\\s+ECC|REDUCER\\s*\\(RE\\)|ECCENTRIC\\s+REDUCER', 'concentric_reducer': '同心异径|CONC\\.?\\s*REDUCER|CONCENTRIC\\s+REDUCER', 'reducer': '异径|大小头|\\bREDUCER\\b', 'npt_or_pvc': '\\bNPT\\b|\\bPVC\\b'}
MATERIAL_IDENTIFICATION_MODE = 'A'
MATERIAL_CODE_PREFIX_PATTERNS = {'pipe': '^P', 'flange': '^F', 'elbow': '^(?:45EL|90EL)', 'tee': '^(?:RT|T)', 'branch_outlet': '^(?:HC|O)', 'cap': '^CAP', 'valve': '^V', 'eccentric_reducer': '^RE', 'concentric_reducer': '^RC', 'reducer': '^(?:RE|RC)'}
PIPE_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['pipe']
ELBOW_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['elbow']
FLANGE_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['flange']
TEE_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['tee']
BRANCH_OUTLET_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['branch_outlet']
CAP_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['cap']
VALVE_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['valve']
INSTRUMENT_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['instrument']
VALVE_OR_INSTRUMENT_DESC_PATTERN = f'(?:{VALVE_DESC_PATTERN})|(?:{INSTRUMENT_DESC_PATTERN})'
ECCENTRIC_REDUCER_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['eccentric_reducer']
CONCENTRIC_REDUCER_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['concentric_reducer']
REDUCER_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['reducer']
NPT_OR_PVC_DESC_PATTERN = MATERIAL_DESCRIPTION_PATTERNS['npt_or_pvc']
DIRECTION_MIN_SEGMENT_LENGTH = 50.0
DIRECTION_MAX_ANGLE_DEG = 3.0

def description_matches(value, pattern):
    """判断一个材料描述是否命中统一配置的正则表达式。"""
    if pd.isna(value):
        return False
    return bool(re.search(pattern, str(value), re.IGNORECASE))

def description_series_matches(series, pattern):
    """矢量化判断材料描述列是否命中统一配置的正则表达式。"""
    return series.astype('string').str.contains(pattern, na=False, case=False, regex=True)

def material_code_matches(value, component_type):
    """判断材料唯一码是否命中指定元件类型的代码前缀。"""
    pattern = MATERIAL_CODE_PREFIX_PATTERNS.get(component_type)
    if pattern is None or pd.isna(value):
        return False
    return bool(re.search(pattern, str(value).strip(), re.IGNORECASE))

def material_code_series_matches(series, component_type):
    """矢量化判断材料唯一码列的元件类型。"""
    pattern = MATERIAL_CODE_PREFIX_PATTERNS.get(component_type)
    if pattern is None:
        return pd.Series(False, index=series.index, dtype=bool)
    return series.astype('string').str.strip().str.contains(pattern, na=False, case=False, regex=True)

def material_matches(description, material_code, component_type):
    """按当前A/B/C模式判断单个元件的材料类型。"""
    mode = str(MATERIAL_IDENTIFICATION_MODE).strip().upper()
    if mode not in {'A', 'B', 'C'}:
        raise ValueError(f'无效的材料类型识别模式: {MATERIAL_IDENTIFICATION_MODE}')
    desc_pattern = MATERIAL_DESCRIPTION_PATTERNS.get(component_type)
    desc_matched = bool(desc_pattern) and description_matches(description, desc_pattern)
    code_matched = material_code_matches(material_code, component_type)
    if mode == 'A':
        return desc_matched
    if mode == 'B':
        return code_matched
    return desc_matched or code_matched

def material_series_matches(description_series, code_series, component_type):
    """按当前A/B/C模式矢量化判断元件类型。"""
    mode = str(MATERIAL_IDENTIFICATION_MODE).strip().upper()
    if mode not in {'A', 'B', 'C'}:
        raise ValueError(f'无效的材料类型识别模式: {MATERIAL_IDENTIFICATION_MODE}')
    desc_pattern = MATERIAL_DESCRIPTION_PATTERNS.get(component_type)
    desc_mask = description_series_matches(description_series, desc_pattern) if desc_pattern else pd.Series(False, index=description_series.index, dtype=bool)
    code_mask = material_code_series_matches(code_series, component_type)
    if mode == 'A':
        return desc_mask
    if mode == 'B':
        return code_mask
    return desc_mask | code_mask

def row_material_matches(row, side, component_type):
    """按行及侧别（1/2）判断元件类型。"""
    return material_matches(row.get(f'描述{side}'), row.get(f'材料唯一码{side}'), component_type)

def dataframe_side_material_matches(df_context, side, component_type):
    """按DataFrame及侧别（1/2）矢量化判断元件类型。"""
    return material_series_matches(df_context[f'描述{side}'], df_context[f'材料唯一码{side}'], component_type)

def classify_component(description, material_code):
    """按当前识别模式将元件归一为拓扑判向所需的类型。"""
    component_types = ('elbow', 'tee', 'branch_outlet', 'cap', 'pipe', 'flange', 'eccentric_reducer', 'concentric_reducer', 'reducer', 'valve', 'instrument')
    for component_type in component_types:
        if material_matches(description, material_code, component_type):
            if component_type in {'eccentric_reducer', 'concentric_reducer'}:
                return 'reducer'
            return component_type
    return 'other'
