"""Discover native standards and prepare an isolated ISODRAFT option snapshot."""
from codecs import BOM_UTF8
from pathlib import Path
import re

from app.domain.models import InputError
from app.engines.pdms_environment import project_environment
from app.parsers.text import decode_text


OPTION_EXTENSIONS = {'.met', '.imp'}
MAX_OPTION_SIZE = 512 * 1024

# Settings saved by ISODRAFT's options editor. Input resources can still refer
# to the project's underlays, fonts and symbols. Output paths belong to the run.
LAYOUT_OPTIONS = set('''
    ANGLEACCURACY APPWARETEXT ATTANAME ATEXT ATTEXTS AXES BENDRADIUS BOLTING
    CHARHEIGHT CHARSIZE CHANGE CODECP COFORMAT COIMPP COLUMN COMPIPE CONTINUATIONSYMBOLS
    CONTJOINTS CONTNOTES CONTSHEETS CONTWELDS COORDS COUNITS CUTBACK CUTMARKS
    CUTTINGLIST DATE DELIMITER DIMDIST DIMDISTANCE DIMDISTANCES DIMENSIONS
    DIMLABELS DISTANCES DTEXTS ELEVATION ELEVATIONS EQUIPMENTNUMBERING
    FALLINGLINES FALLSKEWS FIELDSOCKETWELD FINC FINCH FLOWARROWS FRAME INCH INCHES INSULATIONCONTROL
    INSTNAME ISO ISOTYPE ITEMCODE JOINTNUMBERS KEYS LEGLENGTH LINETHICKNESS
    LOGICAL LOOSEFLANGEALLOWANCE MARGIN MATERIALLIST MESSAGEACCURACY MM MTEXTS
    OUTCOM OUTPUT OVERALLSKEWS PARTNOENCLOSURE PBENDNUMBERS PICTURESCALE
    PIPENAMEDELIMITER PLOTDETAILDATA PLOTTINGSCALE POSITION PRECISION
    PROJECTNUMBER REFDIMENSIONS RESERVE SHORTCODE SIZE SKEWBOX SPECBREAK SPLIT
    SPOOLNUMBERS STACKING STACKINGARRANGEMENT SUPPORTS SYMBOLFILE SYMBOLFILENAME
    TAGGING TAPPING TEXTPOSITION TITLEBLOCK TOLERANCE TRACINGCONTROL TRUNCATE
    TTFONT TUBESPLITS UNDERLAY UNDERLAYPLOT UNDERLAYPLOTNAME UNITS WASTAGE
    WASTAGEAREA WELDANGLES WELDID WELDNUMBERS WELDTYPE WITH ZEROLENGTHSKEWS
'''.split())
RUN_OPTIONS = set('''
    BENDTABLEFILE BENDTABLEFILENAME BOLTFILE BOLTFILENAME CLLENGTHFILE
    COMPIPEFILE COMPIPEFILENAME CUTPIPELISTFILE FILE HYPERPLANT MARK MATCONTROL
    MATLISTFILE MATLISTFILENAME MESSAGEFILE MESSAGEFILENAME POSTPROCESS
    REPEATABILITY RETURNFILE RETURNFILENAME SUPPORTFILE SUPPORTFILENAME
    TRANSFERFILE TRANSFERFILENAME WELDTABLEFILE WELDTABLEFILENAME
'''.split())
QUOTED_OR_COMMENT = re.compile(r'''"[^"]*"|'[^']*'|(?:--|\$\*)[^\n]*''')
OPTION_BOUNDARY = re.compile(QUOTED_OR_COMMENT.pattern+r'|\n')


def valid_option_name(name):
    return (0 < len(name) <= 180 and not name.startswith('._')
            and not re.search(r'[\x00-\x1f\x7f/\\:]', name)
            and Path(name).suffix.casefold() in OPTION_EXTENSIONS)


def project_option_files(install, project):
    variable = project.upper()+'ISO'
    roots = project_environment(install, variable).get(variable, '')
    files = {}
    try:
        for root in filter(None, (part.strip().strip('"') for part in roots.split(';'))):
            standard = Path(root)/'std'
            if standard.is_dir():
                for path in standard.iterdir():
                    if path.is_file() and valid_option_name(path.name):
                        files.setdefault(path.name.casefold(), path)
    except OSError as error:
        raise InputError('无法读取 PDMS 工程的标准出图选项目录。') from error
    return sorted(files.values(), key=lambda path: path.name.casefold())


def read_option_file(path):
    try:
        with path.open('rb') as file:
            return file.read(MAX_OPTION_SIZE+1)
    except OSError as error:
        raise InputError(f'无法读取出图模板 {path.name}。') from error


def option_lines(text):
    """Keep ISODRAFT's multi-line quoted table headings intact."""
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    start, number = 0, 1
    for token in OPTION_BOUNDARY.finditer(text):
        if token.group() == '\n':
            line = text[start:token.start()]
            yield number, line
            start, number = token.end(), number+line.count('\n')+1
    if start < len(text):
        yield number, text[start:]


def isolated_options(data):
    if not data or len(data) > MAX_OPTION_SIZE:
        raise InputError('出图模板需要为 512 KB 以内的非空文件。')
    try:
        text = decode_text(data)
    except InputError as error:
        raise InputError('出图模板需要为 UTF-8 或 GB18030 文本。') from error
    commands = ['OPTIONS DEFAULT']
    recognized = False
    for number, raw in option_lines(text):
        line = raw.strip()
        if not line or line.startswith(('--', '$*')):
            continue
        if line == '$.':
            break
        # Inspect the command outside its quoted text and inline comment.
        plain = QUOTED_OR_COMMENT.sub('', line)
        words = plain.upper().split()
        head = words[0] if words else ''
        if '$' in line or re.search(r'''["';|\x00-\x08\x0b-\x1f\x7f]''', plain):
            raise InputError(f'出图模板第 {number} 行包含宏脚本或组合命令，请使用 ISODRAFT 保存的选项文件。')
        if head in LAYOUT_OPTIONS or (head == 'FILE' and words[1:2] == ['SET']):
            commands.append(line)
        elif words == ['OPTIONS', 'DEFAULT']:
            if recognized:
                commands.append('OPTIONS DEFAULT')
        elif head not in RUN_OPTIONS:
            raise InputError(f'出图模板第 {number} 行的命令 {head or "(空)"} 不属于支持的出图选项。')
        recognized = True
    if not recognized:
        raise InputError('出图模板中没有可用的 ISODRAFT 选项。')
    # ISODRAFT uses the BOM to select UTF-8 for non-ASCII template text.
    encoding = 'utf-8-sig' if data.startswith(BOM_UTF8) else 'gb18030'
    return ('\n'.join(commands)+'\n').encode(encoding)
