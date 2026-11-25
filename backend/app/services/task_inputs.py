"""Stage uploads and unambiguously group folder contents into pipeline inputs."""
from dataclasses import dataclass
import hashlib
from pathlib import Path, PurePosixPath
import re
import shutil

from app.domain.models import InputError
from app.services.source_names import system_file

MAX_FILE = 80*1024*1024
MAX_BATCH = 2*1024*1024*1024


def remove_owned_directory(path, root):
    path, root = Path(path).resolve(), Path(root).resolve()
    if path == root or not path.is_relative_to(root):
        raise InputError('临时目录超出了任务工作区。')
    if path.exists():
        shutil.rmtree(path)


def upload_path(name):
    value = name.replace('\\', '/')
    parts = PurePosixPath(value).parts
    if not parts or value.startswith('/') or any(part in {'.', '..'} or part.endswith(('.', ' '))
        or re.search(r'[<>:"|?*\x00-\x1f]', part)
        or re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', part, re.I) for part in parts):
        raise InputError('源文件相对路径无效：'+name)
    return PurePosixPath(*parts)


@dataclass
class SourceFile:
    relative: PurePosixPath
    path: Path
    size: int
    sha256: str

    @property
    def name(self):
        return self.relative.name


class TaskInputs:
    def __init__(self, root, task_id, mode):
        if mode not in {'restore', 'paired'}:
            raise InputError('请选择 IDF 或 IDF＋PLT＋HIT 输入方式。')
        self.mode = mode
        self.directory = Path(root)/'tasks'/task_id/'incoming'
        self.directory.mkdir(parents=True, exist_ok=False)
        self.files, self.total, self.names = [], 0, set()
        self.ignored = 0

    def target(self, name):
        if system_file(name):
            self.ignored += 1
            return None, None
        relative = upload_path(name)
        allowed = {'.idf'} if self.mode == 'restore' else {'.idf', '.plt', '.hit', '.pdf'}
        if relative.suffix.lower() not in allowed:
            return None, None
        key = str(relative).casefold()
        if key in self.names:
            raise InputError('选择的文件中有重复路径：'+str(relative))
        self.names.add(key)
        target = self.directory.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        return relative, target

    def add_bytes(self, name, data):
        relative, target = self.target(name)
        if target is None:
            return
        self.check_size(len(data))
        target.write_bytes(data)
        self.files.append(SourceFile(relative, target, len(data), hashlib.sha256(data).hexdigest()))

    def check_size(self, size):
        self.total += size
        if size > MAX_FILE or self.total > MAX_BATCH:
            raise InputError('单文件不能超过 80 MB，单批上传总量不能超过 2 GB。')

    async def add_upload(self, upload):
        relative, target = self.target(upload.filename or '')
        if target is None:
            return
        size, digest = 0, hashlib.sha256()
        with target.open('wb') as output:
            while chunk := await upload.read(1024*1024):
                size += len(chunk)
                self.total += len(chunk)
                if size > MAX_FILE or self.total > MAX_BATCH:
                    raise InputError('单文件不能超过 80 MB，单批上传总量不能超过 2 GB。')
                digest.update(chunk)
                output.write(chunk)
        self.files.append(SourceFile(relative, target, size, digest.hexdigest()))

    def groups(self, files=None):
        from app.services.input_matching import match_inputs
        plans, rows, unmatched = match_inputs(self, files=files)
        failed = [row for row in rows if row['status'] == 'failed']
        if failed:
            raise InputError(f'{failed[0]["path"]}：{failed[0]["reason"]}')
        if unmatched:
            raise InputError(f'{unmatched[0]["path"]}：{unmatched[0]["reason"]}')
        return plans

