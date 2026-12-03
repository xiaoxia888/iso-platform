"""Owned, redacted native batch execution shared by catalogue and drawing jobs."""
import os
import re
import subprocess
from threading import Thread
import time

from app.domain.models import InputError
from app.engines.diagnostics import read_engine_log
from app.engines.windows_job import ProcessTree
from app.parsers.text import decode_text


def copy_redacted_output(source, target, password):
    patterns = {password.encode('utf-8')}
    try:
        patterns.add(password.encode('gb18030'))
    except UnicodeEncodeError:
        pass
    for line in iter(source.readline, b''):
        for pattern in patterns:
            if pattern:
                line = line.replace(pattern, b'[REDACTED]')
        target.write(line.decode('gb18030', errors='replace').replace(password, '[REDACTED]'))
        target.flush()


def append_engine_messages(directory, password, *files):
    messages = []
    for path in files:
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if b'\x00' in raw:
            continue
        try:
            text = decode_text(raw)
        except InputError:
            text = raw.decode('gb18030', errors='replace')
        if password:
            text = text.replace(password, '[REDACTED]')
        if text.strip():
            messages.append(f'\n--- {path.name} ---\n{text}\n')
    if messages:
        with (directory/'engine.log').open('a', encoding='utf-8') as stream:
            stream.write(''.join(messages))
    return read_engine_log(directory)


def batch_environment(scratch):
    environment = os.environ.copy()
    environment.pop('AVEVA_NOCONSOLE', None)
    directory = str(scratch)
    environment.update(PDMSUSER=directory+'\\', PDMSWK=directory+'\\', TEMP=directory, TMP=directory)
    return environment


def run_batch(install, module, settings, password, macro, directory, progress=lambda *_: None, *, check_cancel=None):
    if module not in {'IsoDraft', 'Paragon','Design'}:
        raise InputError('不支持的 PDMS 模块。')
    if not password:
        raise InputError('请先保存 PDMS 密码，或配置 PDMS_PASSWORD 环境变量。')
    if re.search(r'[\s"&|<>^%/!]', password):
        raise InputError('当前 PDMS 批处理入口不支持该密码中的空白或命令特殊字符。')
    scratch = directory/'scratch'
    scratch.mkdir(exist_ok=True)
    environment = batch_environment(scratch)
    command = ['cmd.exe', '/d', '/c', str(install/'pdms.bat'), module, 'BATCH', settings['project'],
               settings['user']+'/'+password, settings['mdb'], macro.as_posix()]
    started = time.monotonic()
    with (directory/'engine.log').open('w', encoding='utf-8') as output, ProcessTree() as tree:
        # Background servers can have no stdin handle; native ISODRAFT needs a
        # valid handle even in BATCH mode. NUL supplies EOF without a console.
        process = subprocess.Popen(command, cwd=scratch, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        tree.attach(process)
        reader = Thread(target=copy_redacted_output, args=(process.stdout, output, password), daemon=True)
        reader.start()
        progress('PDMS 已启动。')
        try:
            timeout = settings.get('timeout_seconds', 180)
            if check_cancel is None:
                process.wait(timeout=timeout)
            else:
                deadline = started + timeout
                while process.poll() is None:
                    check_cancel()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(module, timeout)
                    try:
                        process.wait(timeout=min(remaining, .5))
                    except subprocess.TimeoutExpired:
                        continue
        except subprocess.TimeoutExpired as error:
            raise InputError('PDMS 运行超时，已终止本任务的引擎进程。') from error
        finally:
            tree.close()
            reader.join(timeout=10)
    return process.returncode, round(time.monotonic()-started, 3)
