"""Prove replayed weld coordinates against the original paired drawing."""
from collections import Counter, defaultdict
from hashlib import sha256
import math
import os
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

from app.domain.geometry import segment_distance, subtract
from app.domain.models import InputError
from app.engines.iso_options import isolated_options, read_option_file
from app.engines.pdms import restore_idf, validate_install, validate_settings
from app.engines.pipe_cuts import pipe_cut_rows
from app.services.locating import infer_hit_offset
from app.services.paired_inputs import with_location_counts
from app.services.pdms_templates import is_synced_idf, source_options_path, synchronized_options, synchronized_settings
from app.services.plot_symbols import cross, native_weld_symbols
from app.services.port_matching import compatible_symbol


METHOD = 'verified-replay-HIT'
LAYOUT_PROTOCOL = 4
logger = logging.getLogger(__name__)
REASONS = {
    'layout': '重放图页与原图定位引用不一致，无法沿用重放坐标。',
    'geometry': '重放位置附近的图元与原图不一致，无法确认原图落点。',
    'conflict': '不同三维焊口对应到相同纸面位置，需核对接口归属。',
    'missing': 'PDMS 未返回唯一的焊口坐标，可结合原图确认位置。',
}


def input_signature(job):
    inputs = job['inputs']
    if is_synced_idf(job):
        inputs = inputs + [item for item in job.get('generated_inputs', []) if Path(item['name']).suffix in {'.plt', '.hit'}]
    return sorted([item['name'], item['sha256']] for item in inputs)


def weld_signature(row):
    return [row['kind'], row['source'], row['xyz_mm'], sorted(row['component_ids'])]


def matching_page(original, replay, replaced_references=()):
    first, second = original.plot, replay.plot
    if (first.width_mm, first.height_mm) != (second.width_mm, second.height_mm):
        return False
    counts = Counter(hit.reference for hit in original.hits)
    before = {(hit.reference, hit.point) for hit in original.hits
              if hit.reference not in replaced_references or counts[hit.reference] != 1}
    after = {(hit.reference, hit.point) for hit in replay.hits}
    if not before <= after:
        return False
    # Identical paths can also verify a sparse page with very few HITs.
    return bool(first.paths and first.paths == second.paths) or (
        len({ref for ref, _ in before}) >= 2 and len({point for _, point in before}) >= 2)


def local_strokes(plot, point):
    x, y = point
    strokes = set()
    for a, b in plot.segments:
        if x < min(a[0], b[0])-1 or x > max(a[0], b[0])+1 or y < min(a[1], b[1])-1 or y > max(a[1], b[1])+1:
            continue
        if segment_distance(point, a, b)[0] <= 1:
            strokes.add(tuple(sorted((a, b))))
    return strokes


def has_added_leader(original, replay, tip):
    """Check for a shaft and two arrowhead strokes added at the existing mark."""
    extra = replay - original
    if not original <= replay or len(extra) != 3:
        return False
    ends = []
    for start, end in extra:
        if math.dist(start, tip) <= .15:
            ends.append(end)
        elif math.dist(end, tip) <= .15:
            ends.append(start)
        else:
            return False
    wings = sorted(ends, key=lambda point: math.dist(point, tip))
    shaft = subtract(wings.pop(), tip)
    length = math.hypot(*shaft)
    if length < 4:
        return False
    axis = tuple(value/length for value in shaft)
    sides = []
    for point in wings:
        vector = subtract(point, tip)
        size = math.hypot(*vector)
        if not .75 <= size <= min(3, length/2):
            return False
        if sum(a*b for a, b in zip(vector, axis)) < .8*size:
            return False
        side = cross(vector, axis)/size
        if not .08 <= abs(side) <= .45:
            return False
        sides.append(side)
    return sides[0]*sides[1] < 0


def paper_point(location):
    return location['x_mm'], location['y_mm']


def conflicts(weld, point, other_points):
    return any(other['weld_id'] != weld['weld_id'] and math.dist(point, pole) <= .18
               and math.dist(weld['xyz_mm'], other['xyz_mm']) > .15 for pole, other in other_points)


def verified_replay(model, original, replay, references, welds, targets, *, locator_owners=None):
    replay_pages = {sheet.number: sheet for sheet in replay}
    offsets, original_symbols = {}, {}
    hits = defaultdict(set)
    for sheet in replay:
        for hit in sheet.hits:
            hits[hit.reference].add((sheet.number, *hit.point))
    # The transfer adapter can replace an owner's component HIT with a weld HIT.
    # A retained component HIT must still agree, even if it moved to another page.
    replaced_by_page = defaultdict(set)
    for weld_id, owner in (locator_owners or {}).items():
        reference = owner.get('reference')
        weld_points = hits.get(references.get(weld_id), ())
        if reference and reference not in hits and len(weld_points) == 1:
            page, _, _ = next(iter(weld_points))
            replaced_by_page[page].add(reference)
    pages = {sheet.number: sheet for sheet in original if sheet.number in replay_pages and
             matching_page(sheet, replay_pages[sheet.number], replaced_by_page[sheet.number])}
    # Include context from located welds so collapsing two ports onto one
    # native HIT cannot produce a plausible-looking but incorrect leader.
    owners, occupied = defaultdict(list), defaultdict(list)
    for row in welds:
        for page, x, y in hits[references.get(row['weld_id'])]:
            owners[page].append(((x, y), row))
        if location := row.get('location'):
            occupied[location['page']].append((paper_point(location), row))

    locations, reasons = {}, {}
    for row in targets:
        key, candidates = row['weld_id'], hits[references.get(row['weld_id'])]
        if len(candidates) != 1:
            reasons[key] = 'conflict' if candidates else 'missing'
            continue
        page, x, y = next(iter(candidates))
        if conflicts(row, (x, y), owners[page]):
            reasons[key] = 'conflict'
            continue
        original_page = pages.get(page)
        if original_page is None:
            reasons[key] = 'layout'
            continue
        if page not in offsets:
            original_symbols[page] = native_weld_symbols(original_page.plot)
            offsets[page] = infer_hit_offset(model, original_page, original_symbols[page])
        (dx, dy), verified_offset = offsets[page]
        point = (x + dx, y + dy)
        plot = original_page.plot
        if not (0 <= point[0] <= plot.width_mm and 0 <= point[1] <= plot.height_mm):
            reasons[key] = 'geometry'
            continue
        strokes = local_strokes(original_page.plot, point)
        if len(strokes) < 3 or min(segment_distance(point, a, b)[0] for a, b in strokes) > .18:
            reasons[key] = 'geometry'
            continue
        replay_strokes = local_strokes(replay_pages[page].plot, point)
        if strokes != replay_strokes:
            # A labeled explicit weld may add a leader to the temporary plot.
            # Even in that case, require an existing mark and all original strokes.
            owner = (locator_owners or {}).get(key, {})
            marks = [symbol['point'] for symbol in original_symbols[page]
                     if math.dist(symbol['point'], point) <= .18 and compatible_symbol(symbol, row.get('kind'))]
            if (not verified_offset or row.get('source') != 'explicit' or owner.get('kind') != 'weld'
                    or len(marks) != 1 or not has_added_leader(strokes, replay_strokes, marks[0])):
                reasons[key] = 'geometry'
                continue
            point = marks[0]
        if conflicts(row, point, occupied[page]):
            reasons[key] = 'conflict'
            continue
        locations[key] = {'page': page, 'x_mm': point[0], 'y_mm': point[1],
                          'method': METHOD, 'references': [references[key]]}
    return locations, reasons


def apply_recovery(job, welds):
    recovery = job.get('weld_location_recovery')
    if not recovery:
        return
    if (job['mode'] != 'paired' and not is_synced_idf(job)) or recovery['inputs'] != input_signature(job):
        job.pop('weld_location_recovery')
        return
    occupied = defaultdict(list)
    for row in welds:
        if location := row.get('location'):
            occupied[location['page']].append((paper_point(location), row))
        row.pop('location_recovery_issue', None)
    proposed = []
    for row in welds:
        entry = recovery['welds'].get(row['weld_id'])
        if not entry:
            continue
        signature = weld_signature(row)
        keep_verified = False
        if (row['source'] == 'explicit' and row.get('topology_port_mm')
                and (entry.get('location') or {}).get('method') == METHOD):
            marker = next((port['component_id'] for port in row['connection_ports']
                           if port['source'] == 'idf-explicit-weld'), None)
            # Only the owners changed. The source weld and the verified sheet
            # are the same, so prefer the replay over a new inferred point.
            keep_verified = entry['source'] == signature or (
                marker is not None and entry['source'] == [*signature[:3], [marker]])
        if entry['source'] != signature and not keep_verified:
            continue
        current = row.get('location')
        if current and (not keep_verified or row.get('location_status') == 'manual'
                        or current.get('method') in {'native-weld-point-HIT', 'explicit-IDF-weld-HIT'}):
            continue
        if location := entry.get('location'):
            proposed.append((row, location))
            occupied[location['page']].append((paper_point(location), row))
        else:
            row['location_recovery_issue'] = entry['reason']
    for row, location in proposed:
        if conflicts(row, paper_point(location), occupied[location['page']]):
            row['location_recovery_issue'] = REASONS['conflict']
        else:
            row.update(location=location, location_status='located', location_candidates=[location])


def replay_settings(service, job, directory):
    settings = dict(service.settings.value)
    origin = job.get('source_origin') or {}
    if origin.get('kind') == 'pdms':
        settings.update({key: origin[key] for key in ('project', 'mdb', 'user') if origin.get(key)})
    digest = origin.get('options_sha256', '')
    data = None
    if len(digest) == 64 and all(char in '0123456789abcdef' for char in digest):
        snapshot = source_options_path(service.store, job['project_id'], digest)
        if snapshot.is_file():
            data = read_option_file(snapshot)
    if data is None:
        original = Path(origin.get('options_file') or '')
        if original.is_absolute() and original.is_file():
            data = read_option_file(original)
    if data is None or digest and sha256(data).hexdigest() != digest:
        _, fallback = validate_settings(settings)
        data = read_option_file(fallback)
    options = directory / 'options.met'
    options.write_bytes(isolated_options(data) + b'MARK DETAIL OFF\nMARK REVISION OFF\nMARK IGNORE ON\nREPEATABILITY OFF\n')
    return dict(settings, options=str(options))


def recover_pipeline(service, job, on_start=None):
    """Finish the initial positioning pass when a compatible engine is available."""
    synchronized = is_synced_idf(job)
    if (job['mode'] != 'paired' and not synchronized) or not job.get('bundle_dir'):
        return False
    signature = input_signature(job)
    saved = job.get('weld_location_recovery') or {}
    evidence = saved['welds'].copy() if saved.get('inputs') == signature else {}
    if saved.get('layout_protocol') != LAYOUT_PROTOCOL:
        retry_reasons = {REASONS['layout'], REASONS['geometry'], REASONS['conflict']}
        evidence = {key: entry for key, entry in evidence.items() if entry.get('reason') not in retry_reasons}

    cut_rows = pipe_cut_rows(job['welds'])
    cuts = {row['weld_id'] for row in cut_rows}
    original_welds = [row for row in job['welds'] if row['source'] != 'imported' and row['weld_id'] not in cuts]
    targets = [row for row in original_welds if not row.get('location')
               and (not synchronized or row.get('number'))
               and evidence.get(row['weld_id'], {}).get('source') != weld_signature(row)]
    if not targets:
        return False
    try:
        settings = synchronized_settings(service.settings.value, job) if synchronized else service.settings.value
        validate_install(settings.get('install', ''))
        password = service.settings.password()
    except (InputError, OSError):
        return False
    if not password:
        return False
    if on_start:
        on_start()

    locations, reasons, error = {}, {}, ''
    try:
        model, pages = service.load(job)
        source = (service.store.directory(job['id']) / 'source.idf').read_bytes()
        root = os.getenv('PDMS_ISO_ENGINE_ROOT')
        if root:
            Path(root).mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='pdms_weld_recovery_', dir=root) as temporary:
            directory = Path(temporary)
            arguments = {}
            try:
                if synchronized:
                    arguments.update(source_options=synchronized_options(service.store, job), locator_probe=True)
                else:
                    settings = replay_settings(service, job, directory)
            except InputError as failure:
                error = str(failure)
            else:
                def probe(name, context, requested):
                    welds = [*context, *cut_rows] if synchronized else context
                    sheets, audit = restore_idf(source, job['name'], settings, password, directory / name, welds=welds, **arguments)
                    return verified_replay(model, pages, sheets, audit.get('weld_references', {}), job['welds'], requested,
                                           locator_owners=audit.get('weld_locator_owners'))

                try:
                    locations, reasons = probe('with_context', targets if synchronized else original_welds, targets)
                except InputError as failure:
                    error = str(failure)
                # Some writers alter the page when many extra references are
                # requested. Retry unresolved pages with fewer markers only.
                retry = [row for row in targets if error or reasons.get(row['weld_id']) == 'layout']
                if not synchronized and retry and len(targets) < len(original_welds):
                    try:
                        more, remaining = probe('only_missing', targets, retry)
                        locations.update(more)
                        reasons.update(remaining)
                        error = ''
                    except InputError as failure:
                        if not locations:
                            error = str(failure)
    except Exception:
        # The original PLT/HIT has already passed validation. A replay failure
        # must leave that drawing and its proven locations available.
        logger.warning('Unable to verify the imported drawing for %s', job['name'], exc_info=True)
        error = '暂未能读取原图和重放定位信息，可查看原图确认落点。'
    for row in targets:
        key = row['weld_id']
        entry = {'source': weld_signature(row)}
        if key in locations:
            entry['location'] = locations[key]
        else:
            entry['reason'] = error or REASONS[reasons.get(key, 'missing')]
        evidence[key] = entry
    job['weld_location_recovery'] = {'inputs': signature, 'welds': evidence, 'layout_protocol': LAYOUT_PROTOCOL}
    apply_recovery(job, job['welds'])
    found = sum(bool(row.get('location')) for row in targets)
    if found:
        job['summary']['located'] = sum(bool(row.get('location')) for row in job['welds'])
        if job.get('paired_input'):
            job['paired_input'] = with_location_counts(job['paired_input'], job['welds'])
    from app.services.jobs import event
    event(job, f'已用原图和 PDMS 校核焊口位置，新增定位 {found} 个，仍待定位 {len(targets) - found} 个。')
    return True
