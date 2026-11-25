"""Write a filterable Excel sheet with literal cell values."""
import io
import math
import re
import zipfile
from xml.sax.saxutils import escape, quoteattr

XLSX_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
CROSS_LINE_FILL = 'FFEAF3FF'
INVALID_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')


def column_name(index):
    name = ''
    while index:
        index, character = divmod(index - 1, 26)
        name = chr(65 + character) + name
    return name


def table_workbook(title, headers, widths, rows, *, highlight=None):
    columns = [column_name(i) for i in range(1, len(headers) + 1)]

    def row_xml(values, index, style):
        cells = []
        for column, value in zip(columns, values):
            cell = f'<c r="{column}{index}" s="{style}"'
            if type(value) in (int, float) and math.isfinite(value):
                cells.append(f'{cell}><v>{value}</v></c>')
            else:
                text = escape(INVALID_XML.sub('', str(value) if value is not None else '')[:32767])
                cells.append(f'{cell} t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>')
        return f'<row r="{index}">' + ''.join(cells) + '</row>'

    data = [row_xml(headers, 1, 1)]
    for index, row in enumerate(rows, 2):
        data.append(row_xml(row, index, 2 if highlight and highlight(row) else 0))
    used = f'A1:{columns[-1]}{len(data)}'
    cols = ''.join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>'
                   for i, width in enumerate(widths, 1))
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml',
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{XLSX_MEDIA_TYPE}.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>')
        archive.writestr('_rels/.rels',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>')
        archive.writestr('xl/workbook.xml',
            f'<workbook xmlns="{NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name={quoteattr(title)} sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr('xl/_rels/workbook.xml.rels',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>')
        archive.writestr('xl/styles.xml',
            f'<styleSheet xmlns="{NS}"><fonts count="2">'
            '<font><sz val="11"/><name val="Microsoft YaHei"/></font>'
            '<font><b/><sz val="11"/><name val="Microsoft YaHei"/></font></fonts>'
            '<fills count="3"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill>'
            f'<fill><patternFill patternType="solid"><fgColor rgb="{CROSS_LINE_FILL}"/><bgColor indexed="64"/></patternFill></fill></fills>'
            '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
            '<cellXfs count="3"><xf xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>'
            '<xf fontId="1" xfId="0" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>'
            '<xf xfId="0" fillId="2" applyFill="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>'
            '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
        archive.writestr('xl/worksheets/sheet1.xml',
            f'<worksheet xmlns="{NS}"><dimension ref="{used}"/>'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews>'
            f'<cols>{cols}</cols><sheetData>{"".join(data)}</sheetData><autoFilter ref="{used}"/></worksheet>')
    return output.getvalue()
