"""Position state shared by current results and legacy annotation projections."""

AUTOMATIC_CUT_METHODS=frozenset({'native-weld-point-HIT','explicit-IDF-weld-HIT',
    'single-pipe-independent-terminal-interpolation','pipe-bracketing-native-anchor-interpolation'})
OLD_CUT_REVIEW_NOTES=frozenset({'新增分段焊口，图纸定位需同时核对原管段两端。',
    '两端定位在同页原生管轴上，分段点为插值位置，需人工复核。',
    '切点按相邻已确认焊口或元件在同页原生管轴上插值，保留 PLT 底图，需复核。'})


def model_rows(rows):
    return [row for row in rows if row.get('xyz_mm') is not None]


def automatic_cut_location(row):
    location=row.get('location')
    return bool(location and row.get('kind')=='bw' and row.get('source')!='explicit'
                and (row.get('source') in {'split','imported'} or row.get('stock_ends_mm'))
                and location.get('method') in AUTOMATIC_CUT_METHODS)


def effective_location_status(row):
    state=row.get('location_status','unresolved')
    return 'located' if state=='inferred' and automatic_cut_location(row) else state


def end_weld_ids(job):
    return {row['weld_id'] for row in job.get('welds', []) if row.get('connection_role') == 'pipeline-end'}


def ends_missing_from_native_base(job):
    base_ids = job.get('engine_audit', {}).get('end_weld_ids')
    if job['mode'] == 'restore' and job.get('pages') and base_ids is not None:
        return end_weld_ids(job).difference(base_ids)
    return set()


def location_notes(row):
    notes=row.get('review_notes',[])
    if automatic_cut_location(row):
        notes = [note for note in notes if note not in OLD_CUT_REVIEW_NOTES]
    if row.get('boundary_evidence', {}).get('status') == 'fitting-end':
        old_message = f'跨管线末端接口：{row.get("other_pipeline", "")}；相邻管线尚未参与本次端口核对。'
        notes = [note for note in notes if note != old_message]
    return notes
