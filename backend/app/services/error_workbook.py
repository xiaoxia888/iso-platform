"""One small, formula-free Excel workbook for material maintenance."""
from collections import OrderedDict
import io
import re
import zipfile
from xml.sax.saxutils import escape

COLUMNS=['管线号','材料代码','材料描述','错误原因','候选材质','受影响元件数']


def material_rows(jobs):
    grouped=OrderedDict()
    for job in jobs:
        for issue in job.get('segmentation',{}).get('issues') or []:
            key=(job['id'],issue['code'],issue['description'],issue['reason'],tuple(issue['matches']))
            row=grouped.setdefault(key,[job['name'],issue['code'],issue['description'],issue['reason'],'、'.join(issue['matches']),0])
            row[-1]+=1
    return list(grouped.values())


def workbook_bytes(rows):
    def cell(value,column,row):
        ref=chr(65+column)+str(row)
        if isinstance(value,int):return f'<c r="{ref}" s="{1 if row==1 else 0}"><v>{value}</v></c>'
        text=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','',str(value))[:32767]
        return f'<c r="{ref}" t="inlineStr" s="{1 if row==1 else 0}"><is><t xml:space="preserve">{escape(text)}</t></is></c>'
    data=''.join(f'<row r="{i}">'+''.join(cell(value,c,i) for c,value in enumerate(row))+'</row>' for i,row in enumerate([COLUMNS,*rows],1))
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>')
        z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/workbook.xml',f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="材质错误清单" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr('xl/styles.xml',f'<styleSheet xmlns="{ns}"><fonts count="2"><font><sz val="11"/><name val="Microsoft YaHei"/></font><font><b/><sz val="11"/><name val="Microsoft YaHei"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="2"><xf xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf><xf fontId="1" xfId="0" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
        widths=[32,22,70,30,32,18]
        cols=''.join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>' for i,width in enumerate(widths,1))
        z.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="{ns}"><dimension ref="A1:F{len(rows)+1}"/><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews><cols>{cols}</cols><sheetData>{data}</sheetData><autoFilter ref="A1:F{len(rows)+1}"/></worksheet>')
    return output.getvalue()
