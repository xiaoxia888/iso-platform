"""Global material contracts and bounded matching shared by import and drawing."""
from functools import lru_cache
import unicodedata

import regex
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.models import InputError


def normalize(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).upper().split())


def normalize_code(value):
    return normalize(value).lstrip('/')


def term_pattern(term):
    pieces = regex.split(r'\s+', normalize(term))
    expression = r'\s*'.join(regex.escape(piece) for piece in pieces)
    expression = regex.sub(r'(?<=[A-Z])(?=\d)', r'\\s*', expression)
    return r'(?<![A-Z0-9])'+expression+r'(?![A-Z0-9])'


class MaterialInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=160)
    group: str | None = None
    aliases: list[str] = Field(default_factory=list, max_length=100)
    patterns: list[str] = Field(default_factory=list, max_length=30)
    codes: list[str] = Field(default_factory=list, max_length=300)
    description: str = Field(default='', max_length=2000)
    enabled: bool = True
    revision: int | None = Field(default=None, ge=1)

    @field_validator('name')
    @classmethod
    def valid_name(cls, value):
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError('材质名称需要为非空单行文本。')
        return value

    @field_validator('group')
    @classmethod
    def valid_group(cls, value):
        if value not in {None, 'CS', 'SS'}:
            raise ValueError('分段分组需要为 CS、SS 或未分类。')
        return value

    @field_validator('aliases', 'codes')
    @classmethod
    def valid_terms(cls, values):
        result = []
        for value in values:
            value = value.strip()
            if not value or len(value) > 300 or any(ord(c) < 32 for c in value):
                raise ValueError('术语和编码应为不超过 300 字符的非空单行文本。')
            if value not in result:
                result.append(value)
        return result

    @field_validator('patterns')
    @classmethod
    def valid_patterns(cls, values):
        for value in values:
            if not value or len(value) > 300:
                raise ValueError('正则表达式应为 1～300 字符。')
            try:
                pattern = regex.compile(value, regex.I)
                if pattern.search('', timeout=.02):
                    raise ValueError('正则不能匹配空文本。')
            except (regex.error, TimeoutError) as error:
                raise ValueError('正则表达式无效或匹配超时。') from error
        return list(dict.fromkeys(values))


class MaterialResolver:
    def __init__(self, materials, native=(), version=0):
        self.version = version
        self.materials = {row['id']: row for row in materials}
        self.grades = {normalize(row['name']): {row['id']} for row in self.materials.values()}
        self.terms_for_text = lru_cache(maxsize=2048)(self._lookup_terms)
        self.exact_codes, self.native_refs, self.native_text = {}, {}, {}
        self.review = {'native_reference': set(), 'material_code': set(), 'native_text': set()}
        self.terms = []
        for row in self.materials.values():
            for code in row.get('codes', []):
                self.exact_codes.setdefault(normalize_code(code), set()).add(row['id'])
            if not row['enabled']:
                continue
            for pattern in [term_pattern(term) for term in [row['name'], *row.get('aliases', [])]]:
                self.terms.append((row['id'], regex.compile(pattern, regex.I), False))
            for pattern in row.get('patterns', []):
                self.terms.append((row['id'], regex.compile(pattern, regex.I), True))
        for row in native:
            material_id = row.get('material_id')
            if row.get('ignored'):
                continue
            if row.get('review_required'):
                self.review['native_reference'].update(normalize(v) for v in (row.get('name'), row.get('ref')) if v)
                self.review['material_code'].update(normalize_code(v) for v in row.get('codes', []))
                self.review['native_text'].update(normalize(v) for v in (row.get('xtext'), row.get('ytext'), row.get('ztext')) if v)
                continue
            if material_id not in self.materials:
                continue
            for ref in (row.get('name'), row.get('ref')):
                if ref:
                    self.native_refs.setdefault(normalize(ref), set()).add(material_id)
            for text in (row.get('xtext'), row.get('ytext'), row.get('ztext')):
                if text:
                    self.native_text.setdefault(normalize(text), set()).add(material_id)
            for code in row.get('codes', []):
                self.exact_codes.setdefault(normalize_code(code), set()).add(material_id)

    def result(self, ids, source):
        names = sorted(self.materials[key]['name'] for key in ids)
        if len(ids) != 1:
            return {'status': 'ambiguous', 'name': '', 'group': None, 'source': source, 'matches': names, 'version': self.version}
        row = self.materials[next(iter(ids))]
        status = 'disabled' if not row['enabled'] else 'matched' if row['group'] else 'unclassified'
        return {'status': status, 'material_id': row['id'], 'name': row['name'],
                'group': row['group'], 'source': source, 'matches': names, 'version': self.version}

    def resolve(self, description='', code='', native_ref='', grade=''):
        for value, mapping, source in ((native_ref, self.native_refs, 'native_reference'), (code, self.exact_codes, 'material_code'),
                                       (grade, self.grades, 'grade'),
                                       (description, self.native_text, 'native_text')):
            lookup = normalize_code(value) if source == 'material_code' else normalize(value)
            if value and lookup in self.review.get(source, set()):
                return {'status': 'review', 'name': '', 'group': None, 'source': source, 'matches': [], 'version': self.version}
            ids = mapping.get(lookup) if value else None
            if ids:
                # Item codes such as PA100 describe a catalogue item and can
                # legitimately occur under several material texts. They are
                # not globally unique grade identifiers across specifications.
                if source == 'material_code' and len(ids) > 1:
                    described = set(self.native_text.get(normalize(description), ())) or self.term_ids(description)
                    if grade:
                        described |= {row['id'] for row in self.materials.values() if normalize(row['name']) == normalize(grade)}
                    if len(described) == 1 and described <= ids:
                        return self.result(described, 'material_code+description')
                return self.result(ids, source)
        hits = self.term_ids(description)
        return self.result(hits, 'term') if hits else {'status': 'unknown', 'name': '', 'group': None, 'source': '', 'matches': [], 'version': self.version}

    def term_ids(self, description):
        return set(self.terms_for_text(normalize(description)[:8000]))

    def _lookup_terms(self, value):
        grade_text = regex.sub(r'\b(?:DN|NPS|SCH(?:EDULE)?|PN|CL(?:ASS)?|OD|THK)\s*[-:=]?\s*\d+(?:\.\d+)?[A-Z]?\b', ' ', value)
        grade_text = regex.sub(r'\b\d+(?:\.\d+)?\s*(?:MM|INCH(?:ES)?|IN)\b', ' ', grade_text)
        grade_text = regex.sub(r'\b(?:GB/?T|SH/?T|NB/?T|ISO|EN)\s*\d+(?:\.\d+)?\b', ' ', grade_text)
        hits = set()
        for key, pattern, custom in self.terms:
            try:
                match = pattern.search(value, timeout=.02) if custom else pattern.search(grade_text)
                if match:
                    hits.add(key)
            except TimeoutError as error:
                raise InputError('材质匹配超时，请检查材质库中的正则表达式。') from error
        specific = {key for key in hits if normalize(self.materials[key]['name']) not in {'CS','SS'}}
        if specific:hits=specific
        return frozenset(hits)
