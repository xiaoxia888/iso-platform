"""Run scope calculations in a stoppable process with read-only project data."""
from collections import defaultdict
from contextlib import redirect_stdout
from functools import partial
import json
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic

from app.domain.models import ConflictError, InputError
from app.engines.windows_job import ProcessTree


CALCULATIONS = {'classify', 'weld-number', 'segment', 'number', 'material-number'}
INACTIVITY_SECONDS = 180


class CalculationStopped(Exception):
    pass


class CalculationTimedOut(Exception):
    pass


def read_messages(stream, messages):
    try:
        for line in stream:
            messages.put(json.loads(line))
    except (OSError, ValueError) as error:
        messages.put(error)
    finally:
        messages.put(None)


def run_calculation(root, operation, report, publish, should_stop):
    with TemporaryDirectory(prefix='pdms-iso-calculation-') as directory:
        stage = Path(directory)
        request = {key: operation[key] for key in ('action', 'project_id', 'job_ids', 'object_type', 'enabled')}
        (stage/'request.json').write_text(json.dumps(dict(request, root=str(root))), encoding='utf-8')
        command = [sys.executable, '-B', '-X', 'utf8', '-m', 'app.services.scope_calculations', str(stage)]
        messages = Queue()
        with ProcessTree() as tree:
            process = subprocess.Popen(
                command, cwd=Path(__file__).resolve().parents[2], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, text=True, encoding='utf-8',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            reader = None
            try:
                tree.attach(process)
                reader = Thread(target=read_messages, args=(process.stdout, messages), daemon=True)
                reader.start()
                deadline = monotonic() + INACTIVITY_SECONDS
                last_progress = None
                while True:
                    if should_stop():
                        raise CalculationStopped
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise CalculationTimedOut
                    try:
                        message = messages.get(timeout=min(.2, remaining))
                    except Empty:
                        continue
                    if message is None:
                        if process.wait(timeout=2):
                            raise InputError('计算进程异常退出，可重新运行。')
                        break
                    if isinstance(message, Exception):
                        raise InputError('无法读取计算进度，可重新运行。') from message
                    if message['type'] == 'progress':
                        state = message['state']
                        if state == last_progress:
                            continue
                        report(state)
                        last_progress = state
                    elif message['type'] == 'result':
                        result = stage / f"{message['index']}.json"
                        publish(json.loads(result.read_text(encoding='utf-8')))
                        result.unlink()
                    elif message['type'] == 'error':
                        raise InputError(message['detail'])
                    deadline = monotonic() + INACTIVITY_SECONDS
            finally:
                tree.close()
                if process.poll() is None:
                    process.kill()
                process.wait()
                if reader is not None and reader.ident is not None:
                    reader.join()
                process.stdout.close()


def calculate(service, operation, report, publish):
    action, ids = operation['action'], operation['job_ids']
    if action == 'weld-number':
        from app.services.weld_numbering import calculate_numbered_jobs

        def numbering_progress(phase, step, done, total, pipeline):
            report(phase, pipeline, done=done, total=total, step=step, steps=2)

        publish(calculate_numbered_jobs(service, ids, numbering_progress))
        return

    if action == 'classify':
        from app.services.jobs import event

        report('准备 S/F 划分')
        zones = defaultdict(list)
        for key in ids:
            job = service.store.get(key)
            zones[job.get('zone_id') or key].append(key)
        offset = 0
        for keys in zones.values():
            originals = [service.store.get(key) for key in keys]
            zone_progress = partial(report, offset=offset, pipelines=len(keys))
            for job in originals:
                event(job, '正在划分预制／安装口。')
            results = service.calculate_classifications(originals,isolate_failures=True,progress=zone_progress)
            groups = defaultdict(list)
            for job in results:
                # Publish jacket partners together because S-F024 couples them.
                groups[job['name'].replace('(OUT)', '').strip()].append(job)
            saved = 0
            for group in groups.values():
                zone_progress('保存 S/F 划分',group[0]['name'],done=saved,total=len(keys),step=3,steps=3)
                publish(group)
                saved += len(group)
            offset += len(keys)
        return

    from app.services.segmentation import segment_job
    from app.services.components.editing import update_numbering
    from app.services.material_numbering import prepare_material_numbering
    from app.domain.rules import WeldRules

    resolver = service.materials.resolver() if action in {'segment', 'material-number'} else None
    dimensions = service.materials.dimensions() if action == 'material-number' else None
    stock_rules = None
    if action == 'segment':
        project = service.projects.get(operation['project_id'])
        stock_rules = WeldRules.model_validate(project['rules'])
        report('准备分段规则',material_version=resolver.version,profile_revision=project['profile_revision'])
    phase = {'segment': '计算管线分段', 'number': '计算专项标注编号', 'material-number': '识别待编号的实物元件'}[action]
    for key in ids:
        job = service.store.get(key)
        report(phase, job['name'])
        try:
            if action == 'segment':
                segment_job(service, job, resolver, stock_rules)
            elif action == 'material-number':
                prepare_material_numbering(job, service.load_model(job), resolver, dimensions)
            else:
                update_numbering(service, job, operation['object_type'], operation['enabled'])
        except Exception as error:
            message = str(error) if isinstance(error, (InputError, ConflictError)) else '操作未完成：'+type(error).__name__
            job = service.store.get(key)
            job.update(status='failed', error=message)
        publish([job])


def main(stage):
    from app.services.jobs import Jobs

    operation = json.loads((stage/'request.json').read_text(encoding='utf-8'))
    service = Jobs(Path(operation['root']), start_worker=False, read_only=True)
    protocol = sys.stdout
    result_index = 0

    def send(kind, **payload):
        print(json.dumps(dict(payload, type=kind)), file=protocol, flush=True)

    def report(phase, pipeline='', *, done=None, total=None, step=1, steps=1, offset=0, pipelines=None, **details):
        state = dict(details,phase=phase,current_pipeline=pipeline)
        if done is not None:
            state['phase_progress'] = {'done': done, 'total': total, 'step': step, 'steps': steps}
            if pipelines is not None:
                state['phase_progress'].update(offset=offset,pipelines=pipelines)
        send('progress', state=state)

    def publish(jobs):
        nonlocal result_index
        result_index += 1
        with (stage/f'{result_index}.json').open('w', encoding='utf-8') as stream:
            json.dump(jobs, stream, ensure_ascii=False)
        send('result', index=result_index)

    with redirect_stdout(sys.stderr):
        try:
            calculate(service, operation, report, publish)
        except InputError as error:
            send('error', detail=str(error))


if __name__ == '__main__':
    main(Path(sys.argv[1]))
