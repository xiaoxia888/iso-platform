"""Apply a fixed ISODRAFT profile to a working copy of an ASCII IDF."""
import json
from pathlib import Path

from app.domain.templates import drawing_template
from app.parsers.idf import parse_idf


def apply_template(data, template_id='source'):
    template = drawing_template(template_id)
    if template_id == 'source':
        return data, {'drawing_template': template}
    source = parse_idf(data)
    profile = json.loads((Path(__file__).parent/'profiles/standard-metric.json').read_text(encoding='utf-8'))
    options = profile['options'].copy()
    options[13] = 2 if template_id == 'standard-a2' else 3
    # CHECK encodes bore values differently from E3D. Geometry must retain its unit.
    options[40] = source.options[40]
    options[41] = source.options[41]
    options[70], options[73] = 17, 1  # Native PDF/DXF and HIT
    # Some native transfers finish their reports without plotting if word 72 is cleared.
    options[71] = source.options[71]
    options[78] = source.options[78]  # Keep the adapter's TrueType mode, if used.
    rows = data.removeprefix(b'\xef\xbb\xbf').splitlines()
    header = [''.join(f'{value:8d}' for value in options[i:i+14]).encode('ascii') for i in range(0, 140, 14)]
    # Positive record 3 positions source-project text. The fixed profile owns placement.
    body = []
    skip_note = False
    for row in rows[10:]:
        code = row[:5].strip()
        if template_id == 'standard-a3' and code == b'-410':
            skip_note = True
            continue
        if skip_note and code == b'-1':
            continue
        skip_note = False
        if code != b'3':
            body.append(row)
    if template_id == 'standard-a3':
        # Native A3 footer has room for symbols or the spool explanation, not both.
        # ISODRAFT ATEXT 410 explicitly allows suppressing this explanation.
        position = next(index for index, row in enumerate(body) if row[:5].strip() == b'-6')
        body.insert(position, b' -410')
    working = b'\r\n'.join(header+body)+b'\r\n'
    return working, {'drawing_template': template, 'effective_options': options,
                     'input_options': 'standard profile; source bore unit, projection and font mode preserved'}
