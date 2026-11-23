"""Shared upload policy for real source files rather than OS metadata."""
from pathlib import PurePosixPath


def system_file(name):
    parts = PurePosixPath(name.replace('\\', '/')).parts
    return any(part.startswith('._') or part.casefold() in {
        '__macosx', '.ds_store', 'thumbs.db', 'desktop.ini', '$recycle.bin',
        'system volume information',
    } for part in parts)
