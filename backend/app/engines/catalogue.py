"""Read native catalogue data through PARAGON; never save the source database."""
from collections import defaultdict
import re
import xml.etree.ElementTree as ET

from app.domain.models import InputError
from app.engines.batch import append_engine_messages, run_batch
from app.engines.diagnostics import pdms_error
from app.engines.pdms import validate_settings


def xml_line(tag, expression):
    return (f"!exportValue = {expression}\n"
            "!exportValue = !exportValue.replace('&','&amp;').replace('<','&lt;').replace('>','&gt;')\n"
            f"!exportLines.append('<{tag}>' & !exportValue & '</{tag}>')\n")


def catalogue_macro(destination):
    return ("!exportLines = object ARRAY()\n!exportLines.append('<catalogue-export>')\n"
            "VAR !catalogues COLLECT ALL CATA\n"
            "do !item values !catalogues\n!record = object DBREF(!item)\n"
            +xml_line('catalogue', '!record.name')+"enddo\n"
            "VAR !materials COLLECT ALL SMTE\n"
            "do !item values !materials\n!record = object DBREF(!item)\n!exportLines.append('<material>')\n"
            +xml_line('name', '!record.name')+xml_line('ref', '!record.ref.string()')
            +"VAR !catalogueName NAME OF CATA OF $!item\n"+xml_line('catalogue', '!catalogueName')
            +xml_line('xtext', '!record.xtex')+xml_line('ytext', '!record.ytex')+xml_line('ztext', '!record.ztex')
            +"!exportLines.append('</material>')\nenddo\n"
            "VAR !components COLLECT ALL SPCO\n"
            "do !item values !components\n!record = object DBREF(!item)\n"
            "if (!record.matxt.set()) then\n!exportLines.append('<link>')\n"
            +xml_line('material-ref', '!record.matxt.ref.string()')+xml_line('component', '!record.name')
            +"!exportLines.append('</link>')\nendif\nenddo\n"
            "!exportLines.append('</catalogue-export>')\n"
            f"!exportFile = object FILE('{destination.as_posix()}')\n"
            "!exportFile.writefile('OVERWRITE', !exportLines)\nFINISH\n")


def parse_catalogue(data):
    if len(data) > 80*1024*1024 or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise InputError('材质目录文件过大或包含不支持的 XML 声明。')
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise InputError('PDMS 材质目录 XML 不完整，未更新材质库。') from error
    if root.tag != 'catalogue-export':
        raise InputError('不是本平台导出的 PDMS 材质目录文件。')
    links = defaultdict(set)
    for link in root.findall('link'):
        name = link.findtext('component', '').strip().lstrip('/')
        if name:
            links[link.findtext('material-ref', '').strip()].update((name, name.rsplit('/', 1)[-1]))
    records = []
    for item in root.findall('material'):
        row = {key: item.findtext(key, '').strip() for key in ('name', 'ref', 'catalogue', 'xtext', 'ytext', 'ztext')}
        if not row['name']:
            raise InputError('材质目录存在缺少名称的记录。')
        row['codes'] = sorted(links.get(row['ref'], ()))
        records.append(row)
    return records, sorted({item.text for item in root.findall('catalogue') if item.text})


def export_catalogue(settings, password, directory):
    install, _ = validate_settings(settings)
    if not str(directory).isascii() or re.search(r'[\r\n"&|<>^%!$]', str(directory)):
        raise InputError('PDMS 临时目录必须为安全的英文路径。')
    directory.mkdir(parents=True, exist_ok=False)
    destination = directory/'materials.xml'
    macro = directory/'catalogue.mac'
    macro.write_text(catalogue_macro(destination), encoding='ascii')
    messages = directory/'scratch'/'mess'
    try:
        code, seconds = run_batch(install, 'Paragon', settings, password, macro, directory)
    except InputError as error:
        raise pdms_error(str(error), append_engine_messages(directory, password, messages)) from error
    text = append_engine_messages(directory, password, messages)
    if code or not destination.is_file():
        raise pdms_error('PARAGON 未完成材质目录导出。', text)
    records, catalogues = parse_catalogue(destination.read_bytes())
    return records, {'engine': 'PDMS PARAGON', 'project': settings['project'], 'mdb': settings['mdb'],
                     'catalogues': catalogues, 'catalogue_count': len(catalogues), 'seconds': seconds,
                     'scope': '配置 MDB 中全部可读取的目录库'}
