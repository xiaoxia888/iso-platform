from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path

from app.domain.models import InputError
from app.engines.pdms import validate_settings

DEFAULT = {'install': '', 'project': 'SAM', 'user': 'SYSTEM', 'mdb': '/SAMPLE', 'options': '', 'timeout_seconds': 180}


def protect(value: bytes, decrypt=False) -> bytes:
    if os.name != 'nt':
        raise InputError('此系统不支持 Windows 凭据加密，请使用 PDMS_PASSWORD 环境变量。')
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buffer = (ctypes.c_ubyte*len(value)).from_buffer_copy(value)
    source, target = Blob(len(value), buffer), Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    if decrypt:
        okay = crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target))
    else:
        okay = crypt.CryptProtectData(ctypes.byref(source), 'PDMS ISO Platform', None, None, None, 1, ctypes.byref(target))
    if not okay:
        raise InputError('无法读取本机加密凭据，请重新保存 PDMS 密码。')
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel = ctypes.WinDLL('kernel32')
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree(target.data)


class Settings:
    def __init__(self, root):
        self.path = root/'settings.json'
        self.value = DEFAULT | (json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {})
        if not self.value['install']:
            detected = os.environ.get('PDMS_INSTALL', '').rstrip(';\\/')
            if detected:
                self.value['install'] = detected

    def password(self):
        if os.environ.get('PDMS_PASSWORD'):
            return os.environ['PDMS_PASSWORD']
        secret = self.value.get('password_encrypted')
        try:
            return protect(base64.b64decode(secret), decrypt=True).decode('utf-8') if secret else ''
        except (ValueError, UnicodeError) as error:
            raise InputError('无法读取本机加密凭据，请重新保存 PDMS 密码。') from error

    def public(self):
        value = {key: self.value[key] for key in DEFAULT}
        credential_error = ''
        try:
            value['password_configured'] = bool(self.password())
        except InputError as error:
            value['password_configured'], credential_error = False, str(error)
        try:
            validate_settings(value)
            value['available'], value['message'] = True, '引擎路径和配置文件可用；登录与许可证将在还原时验证。'
        except InputError as error:
            value['available'], value['message'] = False, str(error)
        if credential_error:
            value['message'] += ' '+credential_error
        return value

    def update(self, values):
        unknown = values.keys()-DEFAULT.keys()-{'password'}
        if unknown:
            raise InputError('未知引擎配置字段。')
        updated = self.value | {key: value for key, value in values.items() if key in DEFAULT}
        if not isinstance(updated['timeout_seconds'], int) or not 10 <= updated['timeout_seconds'] <= 1800:
            raise InputError('引擎超时需要为 10～1800 秒。')
        validate_settings(updated)
        if values.get('password'):
            updated['password_encrypted'] = base64.b64encode(protect(values['password'].encode('utf-8'))).decode('ascii')
        staged = self.path.with_suffix('.json.tmp')
        staged.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding='utf-8')
        staged.replace(self.path)
        self.value = updated
        return self.public()
