"""Extract literal symbol definitions; no Lua evaluation or installed runtime."""
import hashlib
import re

from app.domain.models import InputError


def _without_comments(text):
    output = list(text)
    index = 0
    while index < len(text):
        if text[index] in '\"\'':
            quote = text[index]
            index += 1
            while index < len(text):
                if text[index] == '\\': index += 2
                elif text[index] == quote:
                    index += 1
                    break
                else: index += 1
        elif text.startswith('--', index):
            block = re.match(r'--\[(=*)\[', text[index:])
            if block:
                close = ']' + block[1] + ']'
                end = text.find(close, index + block.end())
                end = len(text) if end < 0 else end + len(close)
            else:
                end = text.find('\n', index)
                if end < 0: end = len(text)
            for position in range(index, end):
                if text[position] not in '\r\n': output[position] = ' '
            index = end
        else: index += 1
    return ''.join(output)


def _tables(text, start):
    stack, leaves = [], []
    index = start
    while index < len(text):
        char = text[index]
        if char in '\"\'':
            quote = char
            index += 1
            while index < len(text):
                if text[index] == '\\': index += 2
                elif text[index] == quote: break
                else: index += 1
        elif char == '{': stack.append(index)
        elif char == '}':
            if not stack: break
            opened = stack.pop()
            body = text[opened:index+1]
            if not re.search(r'\{', body[1:]): leaves.append((opened, body))
            if not stack: return leaves
        index += 1
    raise InputError('SKEY 定义表不完整，未导入。')


def extract_catalogue(data: bytes, source_name: str):
    if len(data) > 8*1024*1024:
        raise InputError('SKEY 定义文件过大。')
    try: source = data.decode('utf-8-sig')
    except UnicodeDecodeError: source = data.decode('gb18030')
    text = _without_comments(source)
    effective = {}
    assignments = re.compile(r'^\s*(skeytoglb[12](?:_con)?)\s*\[\s*"([^"\r\n]+)"\s*\]\s*=\s*(?=\{)', re.M)
    for assignment in assignments.finditer(text):
        table, pattern = assignment.group(1, 2)
        entries = []
        for opened, body in _tables(text, assignment.end()):
            fields = dict(re.findall(r'\["(m_\w+)"\]\s*=\s*"([^"\r\n]*)"', body))
            if 'm_item' not in fields: continue
            condition = re.search(r'\bconfunc\s*=\s*(\w+)', body)
            end_condition = re.search(r'\betfunc\s*=\s*(\w+)', body)
            entries.append({'table': table, 'pattern': pattern.upper(), 'item': fields['m_item'],
                            'variant': fields.get('m_type', ''),
                            'ends': [fields.get(f'm_et_{i}', '') for i in range(1, 5)],
                            'condition': condition[1] if condition else '',
                            'end_condition': end_condition[1] if end_condition else '',
                            'source_line': text.count('\n', 0, opened)+1})
        effective[table, pattern] = entries
    entries = [entry for group in effective.values() for entry in group]
    if not entries: raise InputError('未找到可读取的 SKEY 字面量定义。')
    return {'format': 1, 'source_name': source_name, 'source_sha256': hashlib.sha256(data).hexdigest(),
            'entries': entries}
