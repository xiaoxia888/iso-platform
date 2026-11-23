from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.domain.models import WeldKind

WELD_KINDS = ('bw', 'sw', 'scw', 'olet', 'seton', 'so', 'boss', 'pad', 'tap')
DEFAULT_PREFIXES = dict.fromkeys(WELD_KINDS, '') | {'so':'C', 'boss':'D', 'pad':'C'}
DEFAULT_STOCK_CLEARANCES = {'support_clearance_mm': 250, 'branch_clearance_mm': 150, 'joint_clearance_mm': 150}
NUMBER_RULES = {'prefixes', 'shop_suffix', 'field_suffix', 'weld_type_number_mode', 'pipe_split_number_mode',
                'numbering_order', 'end_weld_mode', 'number_width', 'type_position',
                'classification_position', 'numbering_action', 'addition_suffix', 'threaded_weld_mode'}


def numbering_kind(kind):
    return 'sw' if kind=='tap' else kind


class StockLengthsByDn(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    threshold_dn: int = Field(default=50, gt=0, le=10000)
    small_length_m: float = Field(default=6, gt=0, le=1000)
    large_length_m: float = Field(default=12, gt=0, le=1000)


class WeldRules(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    cs_length_m: float = Field(default=12, gt=0, le=1000)
    ss_length_m: float = Field(default=6, gt=0, le=1000)
    stock_by_dn: StockLengthsByDn | None = None
    short_remainder_mode: Literal['merge', 'cut'] = 'merge'
    min_remainder_m: float = Field(default=0.2, ge=0)
    support_clearance_mm: float = Field(default=0, ge=0)
    branch_clearance_mm: float | None = Field(default=None, ge=0, le=10000)
    joint_clearance_mm: float = Field(default=0, ge=0, le=10000)
    end_weld_mode: Literal['platform', 'idf-auto', 'deal-end'] = 'platform'
    threaded_weld_mode: Literal['explicit', 'ports'] = 'ports'
    prefixes: dict[WeldKind, str] = Field(default_factory=lambda: dict(DEFAULT_PREFIXES))
    shop_suffix: str = 'S'
    field_suffix: str = 'F'
    weld_type_number_mode: Literal['configured', 'all', 'none'] = 'configured'
    pipe_split_number_mode: Literal['pipe-end', 'sequence'] = 'sequence'
    numbering_order: Literal['default', 'main-first', 'branch-first', 'flow'] = 'default'
    numbering_action: Literal['regenerate', 'supplement'] = 'regenerate'
    number_width: int = Field(default=1, ge=1, le=8)
    type_position: Literal['before', 'after', 'hidden'] = 'before'
    classification_position: Literal['before', 'after', 'hidden'] = 'after'
    addition_suffix: str = ''
    material_groups: dict[str, Literal['CS', 'SS']] = Field(default_factory=dict)

    @model_validator(mode='before')
    @classmethod
    def migrate_rules(cls, values):
        if not isinstance(values, dict):
            return values
        values = dict(values)
        if 'separate_configured_types' in values:
            legacy = values.pop('separate_configured_types')
            values.setdefault('weld_type_number_mode', 'configured' if legacy else 'none')
        compatibility = values.pop('ep3d', None)
        if compatibility is not None:
            if not isinstance(compatibility, dict):
                raise ValueError('旧版焊口规则格式不正确。')
            # These values took precedence while the old mode was selected.
            values.update(DEFAULT_STOCK_CLEARANCES, numbering_order='main-first', short_remainder_mode='cut')
            values.update(compatibility)
        return values

    @field_validator('shop_suffix', 'field_suffix', 'addition_suffix')
    @classmethod
    def label(cls, value):
        if value != value.strip() or len(value) > 16 or any(ord(char) < 32 for char in value):
            raise ValueError('编号标记需要为不超过 16 个字符的单行文本，首尾不能有空白。')
        return value

    @field_validator('prefixes')
    @classmethod
    def prefix_labels(cls, values):
        for value in values.values():
            cls.label(value)
        result=DEFAULT_PREFIXES | values
        result['tap']=result['sw']
        return result

    @model_validator(mode='after')
    def lengths(self):
        lengths = (self.stock_by_dn.small_length_m, self.stock_by_dn.large_length_m) if self.stock_by_dn else (self.cs_length_m, self.ss_length_m)
        if self.short_remainder_mode == 'merge' and self.min_remainder_m >= min(lengths):
            raise ValueError('最短余量必须小于当前定尺长度。')
        return self

    def type_mark(self, kind: WeldKind) -> str:
        return '' if self.type_position == 'hidden' else self.prefixes.get(numbering_kind(kind), '')

    def classification_mark(self, classification: str) -> str:
        if self.classification_position == 'hidden':
            return ''
        return {'shop': self.shop_suffix, 'field': self.field_suffix}.get(classification, '')


def base_number(weld: dict, rules: WeldRules) -> str:
    raw = str(weld.get('raw_number', weld['sequence']))
    if weld.get('number_format') == 'inserted':
        return raw
    affix = rules.type_mark(weld['kind'])
    if raw.isdecimal():
        raw = raw.zfill(rules.number_width)
    return raw + affix if rules.type_position == 'after' else affix + raw


def display_number(weld: dict, rules: WeldRules) -> str:
    if weld.get('number_source') == 'manual':
        return weld['manual_number']
    if weld.get('number_source') == 'imported':
        return weld['number']
    if weld.get('number_format') == 'pipe-end':
        return str(weld['raw_number'])
    label = base_number(weld, rules)
    affix = rules.classification_mark(weld['classification'])
    return affix + label if rules.classification_position == 'before' else label + affix
