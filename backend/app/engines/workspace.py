"""Select a writable path that the native Windows drawing tools can read."""
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryFile, gettempdir

from app.domain.models import InputError


def _writable_native_directory(path):
    directory = Path(path).absolute()
    text = str(directory)
    if not text.isascii() or any(character in text for character in "\r\n\"'&|<>^%!$"):
        return None
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryFile(dir=directory):
            pass
    except OSError:
        return None
    return directory


def engine_workspace_root():
    override = os.environ.get('PDMS_ISO_ENGINE_ROOT')
    if override and (directory := _writable_native_directory(override)):
        return directory

    try:
        user_temp = Path(gettempdir()) / 'pdms_iso_platform'
    except OSError:
        user_temp = None
    if user_temp and (directory := _writable_native_directory(user_temp)):
        return directory

    # A Windows profile can have a Unicode name while these locations use ASCII.
    # Use a separate private directory for each profile on shared locations.
    profile = os.environ.get('USERPROFILE') or str(Path.home())
    suffix = sha256(os.fsencode(os.path.normcase(profile))).hexdigest()[:16]
    folder = f'PDMSIsoWorkbench-{suffix}'
    public = os.environ.get('PUBLIC')
    drive = os.environ.get('SystemDrive')
    parents = (
        os.environ.get('PROGRAMDATA'),
        Path(public) / 'Documents' if public else None,
        drive + os.sep if drive else None,
    )
    for parent in parents:
        if parent and Path(parent).is_dir() and (directory := _writable_native_directory(Path(parent) / folder)):
            return directory
    raise InputError('无法创建 PDMS 可用的英文临时目录，请检查临时目录和 ProgramData 的写入权限。')
