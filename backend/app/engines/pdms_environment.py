"""Read the project's local PDMS environment without starting a model session."""
from functools import lru_cache
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from app.domain.models import InputError
from app.engines.batch import batch_environment
from app.engines.workspace import engine_workspace_root


PROJECT_ROOT_VARIABLE = re.compile(r'([A-Z0-9]{3})000')
PROJECT_CONFIGURATION = re.compile(r'[A-Z0-9]{3}000(?:ID)?')


@lru_cache(maxsize=1)
def registered_installations():
    if os.name != 'nt':
        return ()
    import winreg

    locations = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
                                    access=winreg.KEY_READ | view) as programs:
                    for index in range(winreg.QueryInfoKey(programs)[0]):
                        try:
                            with winreg.OpenKey(programs, winreg.EnumKey(programs, index)) as program:
                                name, _ = winreg.QueryValueEx(program, 'DisplayName')
                                if not re.search(r'\bAVEVA\s+(?:Plant|PDMS)\b', str(name), re.I):
                                    continue
                                folder, _ = winreg.QueryValueEx(program, 'InstallLocation')
                                if folder:
                                    locations.append(Path(folder))
                        except OSError:
                            continue
            except OSError:
                continue
    return tuple(dict.fromkeys(locations))


def detect_installation():
    from app.engines.pdms import validate_install

    configured = os.environ.get('PDMS_INSTALL', '').strip().strip('"').rstrip(';')
    if configured:
        try:
            return str(validate_install(configured))
        except (InputError, OSError):
            pass
    candidates = set()
    for folder in registered_installations():
        try:
            for path in (folder, *folder.glob('PDMS*')):
                if (path/'pdms.bat').is_file():
                    candidates.add(validate_install(path))
        except (InputError, OSError):
            continue
    # Multiple local versions require an explicit choice in the workbench.
    return str(next(iter(candidates))) if len(candidates) == 1 else ''


def project_environment(install, variable=None):
    def matches(key):
        return key == variable if variable else PROJECT_CONFIGURATION.fullmatch(key) is not None

    values = {key.upper(): value for key, value in os.environ.items() if matches(key.upper())}
    if not (install/'evars.bat').is_file():
        return values
    with TemporaryDirectory(prefix='pdms_environment_', dir=engine_workspace_root()) as temp:
        directory = Path(temp)
        script = directory/'environment.cmd'
        query = f'if defined {variable} set {variable}' if variable else 'set'
        script.write_text(
            '@echo off\nsetlocal\nset "AVEVA_BRAND=PLANT"\nset "AVEVA_PRODUCT=PDMS"\n'
            f'set "pdms_installed_dir={install}\\"\n'
            'call "%pdms_installed_dir%evars.bat" "%pdms_installed_dir%" >nul 2>nul\n'
            f'{query}\n', encoding='ascii')
        try:
            result = subprocess.run(
                ['cmd.exe', '/d', '/u', '/c', str(script)], cwd=directory,
                env=batch_environment(directory), stdin=subprocess.DEVNULL,
                capture_output=True, encoding='utf-16-le', errors='replace',
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=12)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise InputError('读取本机 PDMS 工程环境失败，请检查引擎安装目录。') from error
        for line in result.stdout.splitlines():
            name, separator, value = line.partition('=')
            if separator and matches(name.upper()):
                values[name.upper()] = value
    return values


def installed_projects(install):
    environment = project_environment(install)
    items = []
    for variable, root in environment.items():
        match = PROJECT_ROOT_VARIABLE.fullmatch(variable)
        if not match or not root.strip() or not Path(root.strip().strip('"')).is_dir():
            continue
        code = match[1]
        name = environment.get(variable+'ID', '').strip().strip('"') or code
        items.append({'code': code, 'name': name})
    return sorted(items, key=lambda item: (item['name'].casefold(), item['code']))
