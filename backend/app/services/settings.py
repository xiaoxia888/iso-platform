from __future__ import annotations

import base64
from collections import deque
import ctypes
from ctypes import wintypes
import hmac
import json
import os
from pathlib import Path
from secrets import token_bytes
from threading import RLock
from uuid import uuid4

from app.domain.models import ConflictError, InputError
from app.engines.pdms import test_connection as probe_connection, validate_settings
from app.engines.pdms_environment import detect_installation

DEFAULT = {'install': '', 'project': 'SAM', 'user': 'SYSTEM', 'mdb': '/SAMPLE', 'options': '', 'timeout_seconds': 180}
IDENTITY = ('project', 'mdb', 'user')
RUNTIME = ('install', 'options', 'timeout_seconds')
LEGACY_CONNECTION = 'legacy-default'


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
        saved = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
        self.value = DEFAULT | saved
        self.lock = RLock()
        self._test_key = token_bytes(32)
        self._verified = deque(maxlen=32)
        if not self.value['install']:
            self.value['install'] = detect_installation()
        if 'connections' not in saved:
            self.value.update(connections={}, default_connection_id=None)
            if saved or os.environ.get('PDMS_PASSWORD'):
                self.value['connections'][LEGACY_CONNECTION] = {
                    'id': LEGACY_CONNECTION, 'name': '常用连接', **self._identity(self.value),
                    'password_encrypted': saved.get('password_encrypted', ''), 'use_environment': True,
                }
                self.value['default_connection_id'] = LEGACY_CONNECTION

    @staticmethod
    def _identity(values):
        return {field: values[field] for field in IDENTITY if field in values}

    @staticmethod
    def _decrypt(secret):
        try:
            return protect(base64.b64decode(secret), decrypt=True).decode('utf-8') if secret else ''
        except (ValueError, UnicodeError) as error:
            raise InputError('无法读取本机加密凭据，请重新保存 PDMS 密码。') from error

    @staticmethod
    def _connection_password(connection):
        if connection.get('use_environment') and os.environ.get('PDMS_PASSWORD'):
            return os.environ['PDMS_PASSWORD']
        return Settings._decrypt(connection.get('password_encrypted'))

    def _saved_connection(self, key):
        connection = self.value['connections'].get(key)
        if not connection:
            raise InputError('找不到所选本机 PDMS 连接，请重新选择。')
        return connection

    def connection_identity(self, key):
        with self.lock:
            return self._identity(self._saved_connection(key))

    def _for_source(self, source):
        connections = self.value['connections']
        if not source:
            return connections.get(self.value['default_connection_id'])
        identity = self._identity(source)
        key = source.get('connection_id')
        selected = connections.get(key)
        if selected and self._identity(selected) == identity:
            return selected
        fallback = next((item for item in connections.values() if self._identity(item) == identity), None)
        if key and not fallback:
            label = ' / '.join(identity.values())
            raise InputError(f'找不到与 {label} 一致的本机 PDMS 连接。请在引擎设置中保存对应连接。')
        return fallback

    def engine_settings(self, source=None):
        with self.lock:
            connection = self._for_source(source)
            values = {field: self.value[field] for field in DEFAULT}
            values.update(self._identity(source or connection or {}))
            if connection:
                values['connection_id'] = connection['id']
            return values

    def password(self, source=None):
        with self.lock:
            connection = self._for_source(source)
            if connection:
                return self._connection_password(connection)
            # Older project and sync records shared the pre-upgrade password.
            legacy = self.value.get('password_encrypted')
            if legacy or LEGACY_CONNECTION in self.value['connections']:
                return os.environ.get('PDMS_PASSWORD') or self._decrypt(legacy)
            return ''

    def credentials(self, source=None):
        with self.lock:
            return self.engine_settings(source), self.password(source) if source else self.password()

    def _signature(self, values, password):
        fields = (os.path.normcase(os.path.abspath(values['install'])), *(values[key] for key in IDENTITY), password)
        return hmac.digest(self._test_key, json.dumps(fields, ensure_ascii=False).encode('utf-8'), 'sha256')

    def _is_verified(self, values, password):
        return bool(password and self._signature(values, password) in self._verified)

    def _public_connection(self, connection):
        payload = {field: connection[field] for field in ('id', 'name', *IDENTITY)}
        try:
            password = self._connection_password(connection)
        except InputError:
            password = ''
        return dict(payload, password_configured=bool(password),
                    verified=self._is_verified(self.value | payload, password))

    def public(self):
        with self.lock:
            value = {key: self.value[key] for key in DEFAULT}
            value['default_connection_id'] = self.value['default_connection_id']
            value['connections'] = [self._public_connection(item) for item in self.value['connections'].values()]
            credential_error = ''
            try:
                password = self.password()
                value['password_configured'] = bool(password)
                verified = self._is_verified(value, password)
            except InputError as error:
                value['password_configured'], verified, credential_error = False, False, str(error)
            try:
                validate_settings(value)
                value['available'] = True
                value['message'] = ('默认连接已通过 ISODRAFT 登录测试。' if verified else
                                    '引擎路径和配置文件可用。可点击「测试连接」核对 PDMS 登录。')
            except InputError as error:
                value['available'], value['message'] = False, str(error)
            if credential_error:
                value['message'] += ' '+credential_error
            return value

    def _save(self, updated):
        active = updated['connections'].get(updated['default_connection_id'])
        updated.update(self._identity(active or DEFAULT))
        staged = self.path.with_suffix('.json.tmp')
        staged.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding='utf-8')
        staged.replace(self.path)
        self.value = updated
        return self.public()

    def _draft(self, values):
        runtime = {key: values.get(key, self.value[key]) for key in RUNTIME}
        identity = self._identity(values)
        return runtime | identity

    def _draft_password(self, draft, connection, password):
        if password:
            return password
        if connection and all(draft[key] == connection[key] for key in ('project', 'user')):
            return self._connection_password(connection)
        raise InputError('请输入该 PDMS 工程和用户的密码。')

    def save_connection(self, values):
        with self.lock:
            key = values.get('id')
            existing = self._saved_connection(key) if key else None
            name = values['name'].strip()
            if not name:
                raise InputError('请输入连接名称。')
            connections = self.value['connections'].copy()
            if any(item['name'].casefold() == name.casefold() and item['id'] != key for item in connections.values()):
                raise InputError('连接名称已存在。')
            key = key or uuid4().hex
            draft = self._draft(values)
            install, _ = validate_settings(draft)
            draft['install'] = str(install)
            entered = values['password']
            if not self._draft_password(draft, existing, entered):
                raise InputError('请输入 PDMS 密码。')
            record = dict(existing or {}, id=key, name=name, **self._identity(draft))
            if entered:
                record.update(password_encrypted=base64.b64encode(protect(entered.encode('utf-8'))).decode('ascii'),
                              use_environment=False)
            connections[key] = record
            return self._save(self.value | draft | {'connections': connections,
                                                   'default_connection_id': self.value['default_connection_id'] or key})

    def verify_connection(self, values):
        with self.lock:
            existing = self._saved_connection(values['id']) if values.get('id') else None
            draft = self._draft(values)
            password = self._draft_password(draft, existing, values['password'])
            signature = self._signature(draft, password)
            if signature in self._verified:
                self._verified.remove(signature)
        probe_connection(draft, password)
        with self.lock:
            if signature not in self._verified:
                self._verified.append(signature)
            return self.public()

    def set_default_connection(self, key):
        with self.lock:
            self._saved_connection(key)
            return self._save(dict(self.value, default_connection_id=key))

    def connection_usage(self, key, store):
        with self.lock:
            identity = self._identity(self._saved_connection(key))
            default_id = self.value['default_connection_id']
            others = [item for item in self.value['connections'].values() if item['id'] != key]
            alternate = any(self._identity(item) == identity for item in others)
            replacements = [{field: item[field] for field in ('id', 'name', *IDENTITY)}
                            for item in others] if default_id == key else []

        def references(path):
            explicit = f"json_extract(payload, '{path}.connection_id') = ?"
            if alternate:
                return explicit, (key,)
            same_identity = ' AND '.join(f"json_extract(payload, '{path}.{field}') = ?" for field in IDENTITY)
            return f'({explicit} OR ({same_identity}))', (key, *identity.values())

        project_match, project_values = references('$.pdms_source')
        sync_match, sync_values = references('$.source_origin')
        with store.connection() as database:
            projects = database.execute(
                "SELECT COUNT(*) FROM entities WHERE kind='project' AND json_extract(payload, '$.deleted_at') IS NULL AND "
                + project_match, project_values,
            ).fetchone()[0]
            pipelines = database.execute(
                "SELECT COUNT(*) FROM jobs WHERE json_extract(payload, '$.source_origin.kind')='pdms' AND "
                + sync_match, sync_values,
            ).fetchone()[0]
        return {'default_connection_id': default_id, 'projects': projects, 'synced_pipelines': pipelines,
                'matching_connection_available': alternate, 'replacements': replacements}

    def delete_connection(self, key, *, expected_default_id, replacement_id=None):
        with self.lock:
            self._saved_connection(key)
            default_id = self.value['default_connection_id']
            if expected_default_id != default_id:
                raise ConflictError('默认连接已变化，请重新核对后删除。')
            remaining = {id_: item for id_, item in self.value['connections'].items() if id_ != key}
            if key == default_id:
                if (remaining or replacement_id) and replacement_id not in remaining:
                    raise InputError('请选择一个保留的连接作为新默认连接。')
                default_id = replacement_id
            elif replacement_id:
                raise InputError('只有删除当前默认连接时才需要指定新默认连接。')
            updated = dict(self.value, connections=remaining, default_connection_id=default_id)
            if key == LEGACY_CONNECTION:
                updated.pop('password_encrypted', None)
            return self._save(updated)

    def update(self, values):
        unknown = values.keys()-DEFAULT.keys()-{'password'}
        if unknown:
            raise InputError('未知引擎配置字段。')
        # Preserve the existing CLI and the legacy settings API.
        with self.lock:
            updated = self.value | {key: value for key, value in values.items() if key in DEFAULT}
            if not isinstance(updated['timeout_seconds'], int) or not 10 <= updated['timeout_seconds'] <= 1800:
                raise InputError('引擎超时需要为 10～1800 秒。')
            validate_settings(updated)
            key = updated['default_connection_id'] or LEGACY_CONNECTION
            connections = updated['connections'].copy()
            record = {'id': key, 'name': '常用连接', 'use_environment': key == LEGACY_CONNECTION}
            record.update(connections.get(key, {}), **self._identity(updated))
            if values.get('password'):
                cipher = base64.b64encode(protect(values['password'].encode('utf-8'))).decode('ascii')
                record['password_encrypted'] = cipher
                if key == LEGACY_CONNECTION:
                    updated['password_encrypted'] = cipher
            connections[key] = record
            return self._save(dict(updated, connections=connections, default_connection_id=key))
