"""Read an independent SKEY snapshot, resolving only supported conditions.

SKEY and p-point conventions follow AVEVA; application-specific definitions
come from the provenance-bearing catalogue snapshot.
"""
from functools import lru_cache
import json
from pathlib import Path
import re


@lru_cache(maxsize=1)
def _snapshot():
    return json.loads((Path(__file__).parents[1]/'data/ep3d_skeys.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=2048)
def _pattern(pattern):
    return re.compile(re.escape(pattern).replace(r'\*\*', '..').replace('@', '.'))


def _matches(pattern, key):
    return bool(_pattern(pattern).fullmatch(key))


def _ends(entry,key):
    values=[value.replace('**',key[-2:]) for value in entry['ends']]
    return [value or values[0] for value in values]


def _condition(name, kind, description, ends):
    if not name: return True
    desc = description.upper()
    normal = kind not in {'tee', 'cross', 'elbow', 'bend', 'support', 'gasket', 'bolt'}
    simple = {'isNormalSmrtln': normal, 'isTee': kind=='tee', 'isCross': kind=='cross',
              'isOLET': kind=='olet', 'isNozBend': kind=='cap',
              'isRfpad': bool(re.search(r'\b(?:RF)?PAD\b|补强板|补强圈', desc)),
              'isSWOlet': bool(re.search(r'\bSW\b|SOCKOLET', desc)) or 'SW' in ends,
              'isSCOlet': 'THREADOLET' in desc or 'SC' in ends,
              'isteeseton2pipe': kind=='tee' and bool(re.search(r'\bPIPE\b|管子', desc)),
              'isPipefixd': kind=='pipe'}
    if name in simple: return simple[name]
    pairs={'isEndTypeSW_SC':r'SW\s*/\s*F?NPT',
           'isEndTypePE_SC':r'PE\s*/\s*M?NPT',
           'isEndTypeFL_SW':r'RF\s*/\s*SW'}
    if name in pairs: return bool(re.search(pairs[name],desc))
    end = re.fullmatch(r'isEnd[Tt]ype(BW|SW|SC|FL|CP|PE|PL|BE)', name)
    if end:
        token = end[1]
        if any(ends): return any(value.startswith(token) for value in ends if value)
        words={'BW':'对接|对焊','SW':'承插|承口|插口','SC':'螺纹','FL':'法兰',
               'PE':'平口|平端','BE':'坡口','PL':'平口|平端','CP':'卡套|压紧'}
        return bool(re.search(words[token],desc))
    if name.startswith('isNormalSmrtln_'):
        tokens = name.removeprefix('isNormalSmrtln_').split('_')
        return normal and all(_condition('isEndType'+token, kind, description, ends) for token in tokens)
    if name == 'isTeeEndType_FL_SC':
        return kind=='tee' and len(ends)>=3 and ends[0].startswith('FL') and ends[2]=='SC'
    if name.lower() in {'isendtypebw_flrf','isendtypebw_lc'}:
        return 'BW' in ends and any(value in ends for value in (
            ('FLRF','FL') if name.lower().endswith('flrf') else ('CP','LC')))
    return None


class SkeyCatalogue:
    def __init__(self, data=None):
        self.data = data if data is not None else _snapshot()
        self.entries = self.data['entries']
        self.exact={}
        self.patterns=[]
        for entry in self.entries:
            if '*' in entry['pattern'] or '@' in entry['pattern']: self.patterns.append(entry)
            else: self.exact.setdefault(entry['pattern'],[]).append(entry)

    @lru_cache(maxsize=8192)
    def resolution(self, key, *, kind='', description='', end_types=()):
        key = key.upper().strip()
        matches = list(self.exact.get(key,[])) + [entry for entry in self.patterns if _matches(entry['pattern'],key)]
        matches.sort(key=lambda entry: ('*' in entry['pattern'] or '@' in entry['pattern'],
                                        not bool(entry['condition'] or entry['end_condition']),
                                        -len(entry['pattern'].replace('*', '').replace('@', ''))))
        unknown=[]
        selected=None
        for entry in matches:
            verdicts = [_condition(entry[field], kind, description, end_types) for field in ('condition', 'end_condition')]
            if any(verdict is False for verdict in verdicts): continue
            if any(verdict is None for verdict in verdicts):
                unknown.append(dict(entry,ends=_ends(entry,key)))
                continue
            selected=dict(entry,ends=_ends(entry,key),source='skey-catalogue',source_sha256=self.data['source_sha256'])
            break
        return {'definition':selected,'unresolved':unknown}

    def lookup(self, key, *, kind='', description='', end_types=()):
        return self.resolution(key,kind=kind,description=description,end_types=end_types)['definition']


@lru_cache(maxsize=1)
def get_skey_catalogue():
    return SkeyCatalogue()
