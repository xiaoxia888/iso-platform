"""Shared counters and pipe-end codes, separate from traversal and port types."""
from collections import defaultdict
import math
import re

from app.domain.branches import WALL_KINDS
from app.domain.models import InputError
from app.domain.rules import base_number, display_number, numbering_kind


def counter_key(row, rules):
    kind=numbering_kind(row['kind'])
    if rules.weld_type_number_mode == 'all': return ('kind', kind)
    if rules.weld_type_number_mode == 'configured': return ('prefix',rules.type_mark(kind))
    return ('shared',)


def number_key(row, number, rules):
    return (numbering_kind(row['kind']),number) if rules.weld_type_number_mode=='all' else number


def endpoint_token(row, rules):
    # The primary code precedes automatic shop/field suffixing. Human numbers
    # are complete text and must not be stripped or rebuilt.
    if row.get('number_source')=='manual': return row['manual_number']
    if row.get('number_source')=='imported': return row['number']
    return base_number(row, rules)


def number_pipe_cuts(rows, rules, reserved, preserved_ids):
    groups = defaultdict(list)
    indexes = {row['weld_id']:index for index,row in enumerate(rows)}
    for row in rows:
        if row['source']=='split' and row.get('stock_ends_mm'):
            a,b = row['stock_ends_mm']
            key = (tuple(a),tuple(b),tuple(sorted(row.get('stock_component_ids',row['component_ids']))))
            groups[key].append(row)
    normal = [row for row in rows if row['source']!='split' and row['kind'] not in WALL_KINDS]
    used = {number_key(row,row['number'],rules) for row in rows if row['source']!='split'} | reserved
    processed = set()
    for (a,b,owners), cuts in groups.items():
        ends = []
        for point in (a,b):
            candidates = [row for row in normal if set(owners).intersection(row['component_ids'])
                          and math.dist(row['xyz_mm'],point)<=.15]
            if candidates:
                end = min(candidates,key=lambda row:indexes[row['weld_id']])
                if end not in ends: ends.append(end)
        ends.sort(key=lambda row:indexes[row['weld_id']])
        stem = '/'.join(endpoint_token(row,rules) for row in ends)
        for index,row in enumerate(cuts,1):
            if row['weld_id'] in preserved_ids:
                processed.add(row['weld_id'])
                continue
            if not stem: continue
            row['number_format']='pipe-end'
            raw = f'{stem}-{index}'
            row['raw_number']=raw
            row['endpoint_weld_ids']=[end['weld_id'] for end in ends]
            if row.get('number_source') not in {'manual','imported'}:
                collision=1
                while number_key(row,str(row['raw_number']),rules) in used:
                    collision+=1
                    row['raw_number']=f'{raw}-{collision}'
            row['number']=display_number(row,rules)
            used.add(number_key(row,row['number'],rules))
            processed.add(row['weld_id'])
    numeric_used = {int(match[0]) for row in rows if row['source']!='split' or row['weld_id'] in processed
                    if (match:=re.search(r'\d+',str(row.get('number',''))))}
    for index,row in enumerate(rows):
        if row['source']!='split' or row['weld_id'] in processed: continue
        if row['weld_id'] in preserved_ids: continue
        previous = next((other for other in reversed(rows[:index]) if other.get('number') and
                         (other['source']!='split' or other['weld_id'] in processed)),None)
        match = re.search(r'\d+',str(previous['number'])) if previous else None
        number = int(match[0])+1 if match else max(numeric_used,default=0)+1
        row['number_format']='sequence'
        while True:
            row['raw_number']=row['sequence']=number
            row['number']=display_number(row,rules)
            if row.get('number_source') in {'manual','imported'} or (
                number not in numeric_used and number_key(row,row['number'],rules) not in used): break
            number+=1
        numeric_used.add(number)
        used.add(number_key(row,row['number'],rules))
        processed.add(row['weld_id'])


def previous_sequence(row, rules):
    raw = row.get('raw_number')
    if row.get('number_source') not in {'manual', 'imported'}:
        if row.get('number_format') == 'inserted':
            return row['sequence']
        if isinstance(raw, int):
            return raw
    label = row.get('manual_number', row['number'])
    classification = rules.classification_mark(row['classification'])
    type_affix = rules.type_mark(row['kind'])
    for affix, position in ((classification, rules.classification_position), (type_affix, rules.type_position)):
        if affix:
            label = label.removeprefix(affix) if position == 'before' else label.removesuffix(affix)
    match = re.search(r'\d+', label)
    return int(match[0]) if match else 0


def insertion_groups(rows, rules, preserved_ids):
    """Use the preceding numbered joint in the type group, then the following one."""
    if not rules.addition_suffix or rules.weld_type_number_mode == 'none':
        return {}
    buckets = defaultdict(list)
    for row in rows:
        if row['source'] != 'split' and numbering_kind(row['kind']) in {'bw', 'sw', 'scw', 'so'}:
            buckets[counter_key(row, rules)].append(row)
    groups = defaultdict(list)
    for bucket in buckets.values():
        anchor = next((row for row in bucket if row['weld_id'] in preserved_ids and row.get('number_format') != 'inserted'), None)
        if anchor is None:
            continue
        for row in bucket:
            if row['weld_id'] in preserved_ids:
                if row.get('number_format') != 'inserted':
                    anchor = row
            else:
                groups[anchor['weld_id']].append((anchor, row))
    return groups


class WeldNumbering:
    """Assign numbers from the ordered weld table with shared counters."""

    def __init__(self, rules, rows, *, preserve_manual=False):
        self.rules = rules
        self.counters = defaultdict(int)
        self.supplement = rules.numbering_action == 'supplement'
        preserved = [row for row in rows if (row.get('manual_number') or row.get('number')) and
                     (self.supplement or preserve_manual and row.get('number_source') in {'manual', 'imported'})]
        self.preserved_ids = {row['weld_id'] for row in preserved} if self.supplement else set()
        self.reserved = {
            number_key(row, row.get('manual_number', row['number']), rules)
            for row in preserved
        }
        self.used = set(self.reserved)
        if self.supplement:
            for row in preserved:
                if row.get('number_source') == 'manual':
                    row['number'] = row['manual_number']
                if row.get('number_format') == 'pipe-end' or row['source'] == 'split' and rules.pipe_split_number_mode == 'pipe-end':
                    continue
                counter = counter_key(row, rules)
                self.counters[counter] = max(self.counters[counter], previous_sequence(row, rules))

    def assign_insertions(self, rows):
        groups = insertion_groups(rows, self.rules, self.preserved_ids)
        inserted = set()
        for group in groups.values():
            index = 0 if len(group) == 1 else 1
            for anchor, row in group:
                stem = endpoint_token(anchor, self.rules)
                suffix = self.rules.addition_suffix
                while True:
                    serial = str(index) if index else ''
                    raw = suffix + serial + stem if serial and self.rules.type_position == 'after' else stem + suffix + serial
                    row.update(number_format='inserted', raw_number=raw, sequence=previous_sequence(anchor, self.rules))
                    row['number'] = display_number(row, self.rules)
                    key = number_key(row, row['number'], self.rules)
                    index += 1
                    if key not in self.used:
                        self.used.add(key)
                        break
                inserted.add(row['weld_id'])
        return inserted

    def assign(self, rows):
        inserted = self.assign_insertions(rows) if self.supplement else set()
        for row in rows:
            if row['weld_id'] in self.preserved_ids or row['weld_id'] in inserted:
                continue
            row.pop('number_format', None)
            row.pop('endpoint_weld_ids', None)
            if row['source'] == 'split' and self.rules.pipe_split_number_mode == 'pipe-end':
                row['sequence'] = 0
                continue
            counter = counter_key(row, self.rules)
            while True:
                self.counters[counter] += 1
                row['sequence'] = row['raw_number'] = self.counters[counter]
                row['number'] = display_number(row, self.rules)
                key = number_key(row, row['number'], self.rules)
                if row.get('number_source') in {'manual', 'imported'} or key not in self.used:
                    self.used.add(key)
                    break

    def finish(self, rows):
        if self.rules.pipe_split_number_mode == 'pipe-end':
            number_pipe_cuts(rows, self.rules, self.reserved, self.preserved_ids)
        validate_numbers(rows, self.rules)
        if len({row['number'] for row in rows}) != len(rows):
            return ['全部类型独立编号存在跨类型同号，请结合连接类型识别，或维护不同前缀。']
        return []


def renumber_welds(rows, rules, *, preserve_manual=False):
    numbering = WeldNumbering(rules, rows, preserve_manual=preserve_manual)
    numbering.assign(rows)
    return numbering.finish(rows)


def validate_numbers(rows, rules):
    seen = set()
    for row in rows:
        number=row.get('number','')
        if not number or number!=number.strip() or len(number)>80 or any(ord(char)<32 for char in number):
            raise InputError('焊口编号需要为 1～80 个字符的单行文本，首尾不能有空白。')
        key=number_key(row,number,rules)
        if key in seen: raise InputError(f'焊口编号 {number} 重复，请调整编号或前缀。')
        seen.add(key)


def refresh_number_labels(rows,rules):
    """S/F may change an existing suffix; it never starts a numbering run."""
    for row in rows:
        if row.get('number_source') in {'manual','imported'}:continue
        if row.get('number') and row.get('raw_number') is not None:row['number']=display_number(row,rules)
    validate_numbers([row for row in rows if row.get('number')],rules)
