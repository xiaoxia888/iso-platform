"""Evidence about supplied plot coverage; missing refs suggest, not prove, pages."""
from app.domain.location_state import effective_location_status


def geometry_alignment(model,sheets):
    references={p.reference for p in model.components if p.kind in {'tee','cross','olet','support'} and p.reference}
    pages=[]
    for sheet in sheets:
        points=list(dict.fromkeys(h.point for h in sheet.hits if h.reference in references))
        if len(points)>20:points=[points[round(i*(len(points)-1)/19)] for i in range(20)]
        def near(point):
            x,y=point
            for (ax,ay),(bx,by) in sheet.plot.segments:
                if x<min(ax,bx)-2 or x>max(ax,bx)+2 or y<min(ay,by)-2 or y>max(ay,by)+2:continue
                dx,dy=bx-ax,by-ay;length=dx*dx+dy*dy
                fraction=max(0,min(1,((x-ax)*dx+(y-ay)*dy)/length)) if length else 0
                if (x-ax-fraction*dx)**2+(y-ay-fraction*dy)**2<=4:return True
            return False
        off=sum(not near(p) for p in points)
        pages.append({'page':sheet.number,'checked':len(points),'off_geometry':off,'suspect':off>=3 and off>=len(points)*.6})
    return {'checked':sum(p['checked'] for p in pages),'off_geometry':sum(p['off_geometry'] for p in pages),
            'suspect':any(p['suspect'] for p in pages),'pages':pages}


def paired_input_report(model,sheets,welds):
    expected=set(model.locators)
    actual={hit.reference for sheet in sheets for hit in sheet.hits}
    missing=sorted(expected-actual)
    numbers=sorted(sheet.number for sheet in sheets)
    gaps=[];gap_count=0;cursor=1
    for number in numbers:
        if number>cursor:
            gap_count+=number-cursor
            gaps.extend(range(cursor,min(number,cursor+max(0,20-len(gaps)))))
        cursor=number+1
    return with_location_counts({'pages':numbers,'reference_count':len(expected),'matched_reference_count':len(expected&actual),'geometry_alignment':geometry_alignment(model,sheets),
            'missing_reference_count':len(missing),'missing_references':missing[:50],
            'missing_page_count':gap_count,'missing_page_numbers':gaps,
            'may_be_incomplete':bool(missing or gap_count)},welds)


def with_location_counts(report,welds):
    if report is None:return None
    located=sum(bool(row.get('location')) for row in welds)
    return dict(report,welds=len(welds),located=located,unlocated=len(welds)-located,
            inferred=sum(effective_location_status(row)=='inferred' for row in welds),
            unlocated_numbers=[row['number'] for row in welds if not row.get('location')][:30])


def paired_input_warnings(report):
    warnings=[]
    alignment=report.get('geometry_alignment',{})
    if alignment.get('suspect'):
        warnings.append(f"HIT 中 {alignment['off_geometry']}/{alignment['checked']} 个管轴／支管根部定位点与 PLT 图元存在布局偏差；自动定位需结合连接顺序和原生轮廓核对，尚未匹配的对象保留待定位。")
    if report['missing_reference_count']:
        warnings.append(f"IDF 有 {report['reference_count']} 个定位引用，配套 HIT 仅匹配 {report['matched_reference_count']} 个；"
                        '可能漏传图页或文件不属于同一批次，请检查全部 PLT／HIT。')
    if report['missing_page_count']:
        warnings.append('配套图页编号不连续，未提供的页号：'+ '、'.join(map(str,report['missing_page_numbers']))+'。')
    return warnings
