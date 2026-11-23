"""Run either IDF path without starting the web interface."""
import argparse
import json
from pathlib import Path
import shutil

from app.domain.models import InputError
from app.domain.rules import WeldRules
from app.domain.templates import TEMPLATES
from app.services.jobs import Jobs


def main(argv=None):
    parser = argparse.ArgumentParser(description='Independent IDF / PLT / HIT weld drawing workflow')
    parser.add_argument('--idf', required=True, type=Path)
    parser.add_argument('--mode', required=True, choices=('paired', 'restore'))
    parser.add_argument('--bundle-dir', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--rules', type=Path)
    parser.add_argument('--template', choices=tuple(TEMPLATES), default='source', help='Drawing frame and layout profile for single IDF restoration')
    parser.add_argument('--engine-settings', type=Path, help='Explicit settings JSON; password is never copied as plaintext')
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    service = Jobs(args.out/'.workspace', start_worker=False)
    try:
        rules = WeldRules.model_validate_json(args.rules.read_text(encoding='utf-8-sig')) if args.rules else WeldRules()
        files = [(args.idf.name, args.idf.read_bytes())]
        if args.mode == 'paired':
            directory = args.bundle_dir or args.idf.parent
            paths = [path for path in directory.iterdir() if path.suffix.lower() in {'.plt', '.hit', '.pdf'}]
            matching = [path for path in paths if path.stem.casefold().startswith(args.idf.stem.casefold()+'_sht_')]
            paths = matching or paths
            files.extend((path.name, path.read_bytes()) for path in sorted(paths))
        if args.engine_settings:
            settings = json.loads(args.engine_settings.read_text(encoding='utf-8-sig'))
            # Accept connection data supplied by the operator; retain only our schema.
            service.settings.update({key: value for key, value in settings.items()
                                     if key in {'install', 'project', 'user', 'mdb', 'options', 'timeout_seconds', 'password'}})
        job = service.create(args.mode, files, rules)
        if args.template != 'source':
            job = service.template(job['id'], args.template, job['revision'])
        job=service.number_welds_batch([job['id']])[0]
        print(json.dumps({'job_id': job['id'], 'pipeline': job['name'], 'summary': job['summary']}), flush=True)
        if args.mode == 'restore':
            service.submit(job['id'], 'restore', job['revision'])
            service.execute(job['id'], 'restore')
            job = service.store.get(job['id'])
            if job['status'] == 'failed':
                raise InputError(job['error'])
        job = service.store.get(job['id'])
        service.submit(job['id'], 'render', job['revision'])
        service.execute(job['id'], 'render')
        job = service.store.get(job['id'])
        if job['status'] == 'failed':
            raise InputError(job['error'])
        for filename in job['artifacts']:
            shutil.copy2(Path(job['artifact_dir'])/filename, args.out/filename)
        print(json.dumps({'status': job['status'], 'result': job['result'], 'output': str(args.out.resolve())}), flush=True)
        return 2 if job['status'] == 'review' else 0
    except (OSError, ValueError) as error:
        print(json.dumps({'status': 'failed', 'error': str(error)}, ensure_ascii=True), flush=True)
        return 1
    finally:
        service.close()


if __name__ == '__main__':
    raise SystemExit(main())
