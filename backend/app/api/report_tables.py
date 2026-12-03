"""Common table filtering, pagination and attachment responses."""
import csv
import io
import math
from urllib.parse import quote

from fastapi.responses import Response

from app.rendering.workbook import XLSX_MEDIA_TYPE, table_workbook


def filtered_rows(rows, search):
    query = search.strip().casefold()
    for row in rows:
        if not query or query in ' '.join(str(value) for value in row['cells'].values()).casefold():
            yield row


def table_page(columns, rows, search, page, limit):
    items = list(filtered_rows(rows, search))
    pages = max(1, math.ceil(len(items) / limit))
    page = min(page, pages)
    return {'columns': columns, 'items': items[(page - 1) * limit:page * limit],
            'total': len(rows), 'filtered': len(items), 'page': page, 'pages': pages, 'limit': limit}


def table_download(title, columns, rows, file_format, widths, *, search=''):
    values = ([item['cells'][column] for column in columns] for item in filtered_rows(rows, search))
    if file_format == 'xlsx':
        headers = {'Content-Disposition': "attachment; filename*=UTF-8''" + quote(f'{title}.xlsx')}
        content = table_workbook(title, columns, [widths.get(column, 13) for column in columns], values)
        return Response(content, media_type=XLSX_MEDIA_TYPE, headers=headers)
    return csv_download(title, columns, values)


def csv_download(title, columns, values):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(columns)
    writer.writerows(values)
    headers = {'Content-Disposition': "attachment; filename*=UTF-8''" + quote(f'{title}.csv')}
    return Response(stream.getvalue().encode('utf-8-sig'), media_type='text/csv; charset=utf-8', headers=headers)
