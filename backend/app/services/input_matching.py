"""Identify pipelines by HIT ownership, then conservative filename containment.

Canonical copies pair pages without modifying any uploaded drawing bytes.
"""
from collections import Counter
import re

from app.domain.models import InputError
from app.domain.file_names import numbered_page, pipeline_stem
from app.parsers.idf import parse_idf
from app.parsers.text import decode_text
from app.rendering.native_pdf import pdf_page_count

PAGE = re.compile(r'(?:[_ -]*(?:sht|sheet|page|plot|drawing)[_ -]*)(\d+)$', re.I)


def normalized(value):
    return re.sub(r'[/!\\]+', '_', value.strip().strip('/')).casefold()


def mentions(value, alias):
    # P1 must not claim P10; numeric export prefixes and page suffixes are fine.
    return bool(re.search(r'(?<![\w])' + re.escape(alias) + r'(?![a-z0-9])', value, re.I)) or bool(
        re.search(r'(?:^|[_ -])' + re.escape(alias) + r'(?:$|[_ -])', value, re.I))


def peer_stem(source):
    return re.sub(r'^\d+[_ ]+', '', source.relative.stem.casefold())


def nearest(plans, source):
    scoped = [p for p in plans if source.relative.is_relative_to(p['source'].relative.parent)]
    if not scoped:
        return plans
    depth = max(len(p['source'].relative.parent.parts) for p in scoped)
    return [p for p in scoped if len(p['source'].relative.parent.parts) == depth]


def content_owner(source, plans):
    if source.relative.suffix.lower() != '.hit':
        return None
    text = decode_text(source.path.read_bytes())
    references = set(re.findall(r'=([^\s]+)\s+\'', text))
    if references:
        owners = [plan for plan in plans if references <= plan['references']]
        if len(owners) == 1:
            # A branch label may still name the parent after exporting it as a separate IDF.
            return owners[0]

    branches = re.findall(r'\bBRANCH\s+(/[^\s\'\"]+)', text, re.I)
    scores = []
    for plan in plans:
        # Only explicit ownership, never miscellaneous drawing text or CONT.ON.
        names = sum(any(normalized(b).startswith(alias + '_') or normalized(b) == alias
                        for alias in plan['aliases']) for b in branches)
        shared = len(references & plan['references'])
        scores.append((names, shared))
    best = max(scores, default=(0, 0))
    owners = [p for p, score in zip(plans, scores) if score == best]
    if best != (0, 0) and len(owners) == 1:
        return owners[0]
    if best[0] > 0:
        raise InputError('HIT 内容同时指向多条管线，无法唯一确认所属 IDF。')
    return None


def match_inputs(inputs, progress=None, *, files=None):
    files = inputs.files if files is None else files
    sources = sorted((f for f in files if f.relative.suffix.lower() == '.idf'),
                     key=lambda f: str(f.relative).casefold())
    if not sources:
        raise InputError('没有找到有效的 IDF 文件；系统辅助文件不会作为 IDF 导入。')
    if len(sources) > 1000:
        raise InputError('一个批次最多接收 1000 条管线。')
    plans, rows = [], []
    for index, source in enumerate(sources, 1):
        if progress:progress(phase='checking',done=index-1,total=len(sources),current=str(source.relative))
        row = {'path': str(source.relative), 'pipeline': '', 'status': 'pending', 'reason': ''}
        rows.append(row)
        try:
            model = parse_idf(source.path.read_bytes())
            row['pipeline'] = model.name
            plans.append({'source': source, 'pipeline': model.name, 'model': model, 'row': row, 'files': [source],
                          'aliases': {normalized(model.name), normalized(source.relative.stem)},
                          'references': {c.reference.lstrip('=') for c in model.components if c.reference}})
        except (InputError, ValueError) as error:
            row.update(status='failed', reason='IDF 内容无法解析：' + str(error))
    counts = Counter(p['pipeline'].casefold() for p in plans)
    for plan in plans:
        if counts[plan['pipeline'].casefold()] > 1:
            plan['row'].update(status='failed', reason='同批次有多份相同管线号的 IDF，请保留一份。')
    unmatched, owners = [], {}
    if inputs.mode == 'paired':
        # HIT ownership is available to related PLT/PDF before filename fallback.
        accessories = sorted((f for f in files if f.relative.suffix.lower() != '.idf'),
                             key=lambda f: (f.relative.suffix.lower() != '.hit', str(f.relative).casefold()))
        for source in accessories:
            try:
                owner = content_owner(source, plans)
                method = 'HIT 文件内管线／元件引用' if owner else ''
                if owner is None:
                    peers = owners.get((str(source.relative.parent).casefold(), peer_stem(source)), [])
                    choices = list({id(p): p for p in peers}.values())
                    if len(choices) == 1:
                        owner, method = choices[0], '同页 HIT 配套文件'
                if owner is None:
                    scope = nearest(plans, source)
                    matches = [p for p in scope if any(mentions(normalized(source.relative.stem), a) for a in p['aliases'])]
                    if len(matches) > 1:
                        specificity = {id(p): max((len(a) for a in p['aliases'] if mentions(normalized(source.relative.stem), a)), default=0) for p in matches}
                        longest = max(specificity.values())
                        matches = [p for p in matches if specificity[id(p)] == longest]
                    scoped_sources = [f for f in sources if source.relative.is_relative_to(f.relative.parent)]
                    if scoped_sources:
                        depth = max(len(f.relative.parent.parts) for f in scoped_sources)
                        scoped_sources = [f for f in scoped_sources if len(f.relative.parent.parts) == depth]
                    choices = matches or (scope if len(scope) == 1 and len(scoped_sources) == 1 else [])
                    if len(choices) != 1:
                        raise InputError('文件名未包含唯一管线号，且文件内容不能确认归属。')
                    owner, method = choices[0], '文件名管线号' if matches else '独立管线目录'
                owner['files'].append(source)
                owner.setdefault('matching', {})[str(source.relative)] = method
                if source.relative.suffix.lower() == '.hit':
                    owners.setdefault((str(source.relative.parent).casefold(), peer_stem(source)), []).append(owner)
            except InputError as error:
                unmatched.append({'path': str(source.relative), 'reason': str(error)})
        for plan in plans:
            if plan['row']['status'] == 'failed':
                continue
            try:
                plan['uploads'], plan['source_files'] = paired_uploads(plan)
            except InputError as error:
                plan['row'].update(status='failed', reason=str(error))
    else:
        for plan in plans:
            plan['uploads'] = [(plan['source'].name, plan['source'].path)]
            plan['source_files'] = [{'name': plan['source'].name, 'path': str(plan['source'].relative),
                                    'sha256': plan['source'].sha256, 'page': None, 'matching': 'IDF'}]
    if progress:progress(phase='importing',done=0,total=len(sources),current='')
    return [p for p in plans if p['row']['status'] != 'failed'], rows, unmatched


def paired_uploads(plan):
    source = plan['source']
    aliases = {plan['pipeline'].casefold(), pipeline_stem(plan['pipeline']).casefold()}
    input_aliases = aliases | {source.relative.stem.casefold()}
    pdfs = [file for file in plan['files'] if file.relative.suffix.lower() == '.pdf']
    combined = pdfs[0] if len(pdfs) == 1 and pdf_page_count(pdfs[0].path) > 1 else None
    pages = {}
    for file in plan['files']:
        suffix = file.relative.suffix.lower()
        if suffix == '.idf' or file is combined:
            continue
        match = PAGE.search(file.relative.stem)
        page = int(match[1]) if match else numbered_page(file.relative.stem, input_aliases)
        if page is None:
            page = 1
        if not 1 <= page <= 1000:
            raise InputError('图页页码必须在 1 至 1000 之间：' + str(file.relative))
        group = pages.setdefault(page, {})
        if suffix in group:
            raise InputError(f'第 {page} 页有多份 {suffix[1:].upper()}，无法唯一配对。'
                             f'涉及文件为 {group[suffix].relative}、{file.relative}。')
        group[suffix] = file
    missing = []
    for page in range(1, max(pages, default=1) + 1):
        for suffix in ('.plt', '.hit'):
            if suffix not in pages.get(page, {}):
                missing.append(f'第 {page} 页 {suffix[1:].upper()}')
        if len(missing) > 20:
            break
    if missing:
        raise InputError('缺少配套文件：' + '、'.join(missing) + '；此管线未导入。')
    uploads = [(source.name, source.path)]
    provenance = [{'name': source.name, 'path': str(source.relative), 'sha256': source.sha256,
                   'page': None, 'matching': 'IDF'}]
    if combined:
        uploads.append((combined.name, combined.path))
        provenance.append({'name': combined.name, 'path': str(combined.relative), 'sha256': combined.sha256,
                           'page': None, 'matching': plan.get('matching', {}).get(str(combined.relative), '')})
    for page, group in sorted(pages.items()):
        stems = {f.relative.stem.casefold() for f in group.values()}
        # Keep native same-name pages as-is; normalize mismatching export prefixes.
        stem = group['.plt'].relative.stem
        if len(stems) != 1 or (numbered_page(stem, input_aliases) is not None and numbered_page(stem, aliases) is None):
            stem = f'drawing{page:03d}'
        for suffix, file in sorted(group.items()):
            name = stem + suffix
            uploads.append((name, file.path))
            provenance.append({'name': name, 'path': str(file.relative), 'sha256': file.sha256,
                               'page': page, 'matching': plan.get('matching', {}).get(str(file.relative), '')})
    return uploads, provenance
