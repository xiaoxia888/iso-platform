"""Adapt E3D and localized PDMS transfer text for the PDMS 12.1 reader."""
from collections import Counter
import re
import unicodedata

from app.domain.models import InputError
from app.domain.branches import WALL_KINDS
from app.domain.geometry import segment_distance
from app.parsers.idf_fields import REPORT_FILE_RECORDS, TEXT_RECORD_WIDTH
from app.parsers.text import decode_text,decode_pdms_text
from app.engines.weld_locators import WELD_LOCATOR_PROTOCOL, locator_owner, return_locator_line

UNSAFE_TEXT = re.compile(r'\S*[^\x00-\x7f\s]\S*|\S*&\S*')
NO_LOCATOR = {'pipe', 'gasket', 'bolt'}
PASSTHROUGH_TEXT_CODES = {-5, -6, -39, -73, -102, -103, -105, -119, *REPORT_FILE_RECORDS}


def token_pattern(labels):
    # Match complete variable-width markers first. Core markers also catch native
    # truncation, which must fail instead of leaving an ASCII fragment on the plot.
    patterns = [re.escape(token) for token in sorted(labels, key=lambda token: (-len(token), token))]
    prefixes = {token[0] for token in labels if not token.startswith('~')}
    patterns.extend(re.escape(prefix)+r'[0-9A-F]{3}' for prefix in sorted(prefixes))
    if any(token.startswith('~') for token in labels):
        patterns.append(r'~[A-Z]')
    return re.compile('|'.join(patterns) if patterns else r'(?!)')


def text_records(code, value):
    chunks = [value[i:i+TEXT_RECORD_WIDTH] for i in range(0, len(value), TEXT_RECORD_WIDTH)] or ['']
    return [f'{code:5d} '+chunks[0], *['   -1 '+chunk for chunk in chunks[1:]]]


def source_text_rows(lines, line):
    # ISODRAFT treats short continuation fields as space-padded when plotting.
    end = line
    while end < len(lines) and lines[end].split(maxsplit=1)[:1] == ['-1']:
        end += 1
    return lines[line-1:end]


def reference_point(component, origin):
    if component.kind in {'elbow', 'bend', 'tee', 'cross', 'olet'}:
        return component.segments[0][1]
    if component.kind in {'support', 'weld'} or (component.kind == 'instrument' and component.segments[0][1] == origin):
        return component.ports[0]
    point = tuple(sum(port[axis] for port in component.ports)/len(component.ports) for axis in range(3))
    if len(component.segments) > 1 and all(segment_distance(point, *segment)[0] >= .15 for segment in component.segments):
        # Averaging the ports of a bent instrument can put the comment off its geometry.
        start, end = next((segment for segment in component.segments if segment[0] != segment[1]),
                          component.segments[0])
        return tuple((a+b)/2 for a,b in zip(start, end))
    return point


def locator_records(reference, point, origin, kind):
    values = [149, *[round((value-base)*100) for value, base in zip(point, origin)], 1, 0, 0, 0, 0]
    widths = (5, 11, 10, 10, 12, 10, 10, 8, 10)
    geometry = ''.join(f'{value:{width}d}' for value, width in zip(values, widths))+',      ,       0 ,    ,      0     0'
    return [geometry, *text_records(-73, f"##={reference} '{kind}'")]


def prepare_ascii_transfer(data, model, welds=(), *, ensure_weld_locators=False, preserve_native_text=False):
    is_e3d = not preserve_native_text and model.exporter.startswith('AVEVA E3D')
    has_localized_text = not preserve_native_text and any(record.code < 0 and not decode_pdms_text(record.text).isascii()
                             for record in model.records if record.code not in PASSTHROUGH_TEXT_CODES)
    if not is_e3d and not has_localized_text and not ensure_weld_locators:
        return data, {}
    source_text = '\n'.join(record.text for record in model.records if record.code < 0)
    prefix = next((letter for letter in 'ZQJXYVWKHLRUTOMNPSG'
                   if not re.search(letter+r'[0-9A-F]{3}', source_text)), None)
    if prefix is None:
        raise InputError('源 IDF 的中文补绘标识空间不足。')
    original = decode_text(data).splitlines()
    options = model.options.copy()
    # Verified by comparing native CHECK exports with each option on/off.
    options[70], options[73] = 17, 1  # PDF+DXF and HYPERPLANT
    truetype = is_e3d or has_localized_text
    if truetype:
        options[78] = 1
    labels = {}

    def encode(match):
        if len(labels) >= 4096:
            raise InputError('IDF 的中文与特殊字符条目过多。')
        value = match[0]
        # One marker per source word, with enough native layout width for CJK.
        # Never insert separators into a word or fit its fragments independently.
        columns = sum(2 if unicodedata.east_asian_width(char) in {'W', 'F'} else 1 for char in value)
        token = f'{prefix}{len(labels):03X}'+'0'*max(0, columns-4)
        labels[token] = match[0]
        return token

    records_text = {}
    for record in model.records:
        if not truetype:
            continue
        if record.code < 0 and record.code not in PASSTHROUGH_TEXT_CODES:
            content = decode_pdms_text(record.text)
            if record.code == -21:
                # Native BOM columns wrap words, not oversized placeholder IDs.
                # Attribute punctuation offers a break without splitting CJK runs;
                # this affects engine layout only, never the business description.
                content = re.sub(r'([;,])(?=\S)', r'\1 ', content)
            if -306 <= record.code <= -301 and not content.isascii():
                # Native item/quantity headings may be limited to two letters.
                token = '~'+chr(ord('A')+(-record.code-301))
                if token in source_text:
                    raise InputError('源 IDF 含与列标题补绘标识冲突的文本。')
                labels[token] = content
                records_text[record.line] = token
            else:
                value = UNSAFE_TEXT.sub(encode, content)
                if value != record.text:
                    records_text[record.line] = value
    references, locators, weld_references = {}, dict(model.locators), {}
    by_id = {component.id: component for component in model.components}
    owner_points, return_points = {}, {}
    weld_owners = set()
    locator_owners = {}
    unanchored = []
    for weld in welds:
        owner = locator_owner(weld, by_id)
        if owner:
            return_line = return_locator_line(owner, weld['xyz_mm'])
            if return_line:
                return_points.setdefault(return_line, []).append(weld)
            else:
                owner_points.setdefault(owner.id, []).append(weld)
            weld_owners.add(owner.id)
            locator_owners[weld['weld_id']] = {'component_id': owner.id, 'kind': owner.kind, 'line': owner.line,
                                              'reference': owner.reference, 'role': 'branch-root' if weld['kind'] in WALL_KINDS else 'joint'}
            if return_line:
                locator_owners[weld['weld_id']]['return_line'] = return_line
        else:
            unanchored.append(weld['weld_id'])
    counts = Counter(component.reference for component in model.components if component.reference)
    by_line = {component.line: component for component in model.components}
    by_reference = {component.reference: component for component in model.components
                    if component.reference and counts[component.reference] == 1 and component.kind not in NO_LOCATOR}
    rows = [''.join(f'{value:8d}' for value in options[i:i+14]) for i in range(0, 140, 14)]

    def add_locator(component):
        reference = component.reference if component.reference and counts[component.reference] == 1 else 'ISO_'+component.id
        references[component.id] = reference
        if reference in locators:
            return
        point = reference_point(component, model.origin_mm)
        locators[reference] = point
        rows.extend(locator_records(reference, point, model.origin_mm, component.kind))

    emitted = set()

    def emit_weld(weld):
        reference = 'WELD_'+weld['weld_id']
        if reference not in locators:
            rows.extend(locator_records(reference, weld['xyz_mm'], model.origin_mm, 'weld point'))
        weld_references[weld['weld_id']] = reference

    def emit(component):
        if component.id in emitted:
            return
        emitted.add(component.id)
        if component.kind not in NO_LOCATOR and component.id not in weld_owners:
            add_locator(component)
        for weld in owner_points.get(component.id, []):
            emit_weld(weld)

    context = None
    weld_with_notes = None
    for record in model.records:
        if weld_with_notes is not None and record.code not in {-37, -36}:
            emit(weld_with_notes)
            weld_with_notes = None
        if record.code >= 0:
            row = original[record.line-1]
            rows.append(row)
            # The 47/53 leg restores the fitting context after the branch runs.
            # Its outlet locator must precede the flow arrow and the next tube.
            for weld in return_points.get(record.line, []):
                emit_weld(weld)
            component = by_line.get(record.line)
            if component:
                context = component
                if not component.reference:
                    if component.kind == 'weld':
                        # Keep the native connection notes attached to their weld.
                        # A locator inserted before them can reflow the entire sheet.
                        weld_with_notes = component
                    else:
                        emit(component)
            continue
        if record.code == -119 and truetype:
            rows.extend(text_records(-119, '/Arial Unicode MS'))
        elif record.code == -5 and truetype:
            rows.extend(text_records(-5, 'AVEVA PDMS Isodraft Mk12.1.SP4.51'))
        elif record.line in records_text:
            rows.extend(text_records(record.code, records_text[record.line]))
        else:
            rows.extend(source_text_rows(original, record.line))
        if record.code == -39:
            ref = record.text.strip().lstrip('=')
            component = context if context and context.reference == ref else by_reference.get(ref)
            if component:
                emit(component)
    if weld_with_notes is not None:
        emit(weld_with_notes)
    working = ('\r\n'.join(rows)+'\r\n').encode('gb18030')
    return working, {'adapter': 'e3d-ascii-to-pdms121' if is_e3d else 'pdms-localized-ascii-to-pdms121' if has_localized_text else 'pdms-ascii-anchors-to-pdms121', 'source_exporter': model.exporter,
                     'localized_protocol': 'word-v2' if truetype else None,
                     'input_options': 'geometry preserved; paired output enabled; source font retained' if not truetype else 'geometry preserved; options 71/74/79 enable PDF/HIT/TrueType',
                     'locators': locators, 'references': references, 'weld_references': weld_references, 'localized_labels': labels,
                     'weld_locator_protocol': WELD_LOCATOR_PROTOCOL, 'weld_locator_owners': locator_owners, 'unanchored_welds': unanchored}


# Preserve the existing adapter entry point for integrations and tests.
prepare_e3d = prepare_ascii_transfer
