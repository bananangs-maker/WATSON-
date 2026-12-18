"""Editable OOXML reports. Charts have embedded workbook data in Word and PPT."""
import base64,io
from html import escape
from pathlib import Path
from docx import Document
from docx.shared import Inches,Pt,RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.part import Part
from docx.opc.packuri import PackURI
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx import Presentation
from pptx.dml.color import RGBColor as PColor
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches as PInches,Pt as PPt
from openpyxl import Workbook
from openpyxl.chart import BarChart,LineChart,Reference
from openpyxl.styles import Font,PatternFill,Alignment
from .db import connection,rows
from .store import facts
from .finance import FORMULAS
from .report_evidence import location_lines

CLASS={'fact':'확인된 사실','calculated':'산출','estimate':'추정','interpretation':'분석 해석','implication':'경영 시사점','user_edit':'사용자 편집','extracted':'추출 (원문 검토 전)'}
MIMES={'docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
 'xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
 'pptx':'application/vnd.openxmlformats-officedocument.presentationml.presentation','pdf':'application/pdf'}


def safe_cell(v):
    if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')):return "'"+v
    return v


def report_sources(report):
    ids=sorted({ref for section in report['sections'] for block in section['blocks'] for ref in block.get('source_ids',[])})
    if not ids:return []
    with connection() as db:
        return rows(db,f"SELECT id,provider,title,url,external_id,reference_date,published_at,source_type,scope FROM documents WHERE id IN ({','.join('?' for _ in ids)}) ORDER BY id",ids)


def chart_type(block):
    return XL_CHART_TYPE.LINE_MARKERS if block.get('chart_kind')=='line' else XL_CHART_TYPE.COLUMN_CLUSTERED


def report_locations(report):
    return list(dict.fromkeys(line for section in report['sections'] for block in section['blocks']
                              for line in location_lines(block)))


def chart_object(block):
    p=Presentation();slide=p.slides.add_slide(p.slide_layouts[6]);data=CategoryChartData()
    data.categories=[str(x) for x in block['categories']]
    for s in block['series']:data.add_series(s['name'],s['values'])
    chart=slide.shapes.add_chart(chart_type(block),PInches(.7),PInches(1),PInches(8),PInches(4.7),data).chart
    chart.has_legend=len(block['series'])>1
    chart.category_axis.tick_labels.font.name='맑은 고딕'
    chart.category_axis.tick_labels.font.size=PPt(11)
    chart.value_axis.tick_labels.font.size=PPt(11)
    return chart


def add_word_chart(doc,block,index):
    chart=chart_object(block)
    package=doc.part.package
    chart_part=Part(PackURI(f'/word/charts/chart{index}.xml'),
        'application/vnd.openxmlformats-officedocument.drawingml.chart+xml',chart.part.blob,package)
    from lxml import etree
    root=etree.fromstring(chart.part.blob)
    ext=root.find('{http://schemas.openxmlformats.org/drawingml/2006/chart}externalData')
    if ext is not None:
        rid=ext.get(qn('r:id'));original=chart.part.rels[rid].target_part
        embed=Part(PackURI(f'/word/embeddings/chart{index}.xlsx'),
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',original.blob,package)
        newrid=chart_part.relate_to(embed,RT.PACKAGE)
        ext.set(qn('r:id'),newrid)
        chart_part._blob=etree.tostring(root,xml_declaration=True,encoding='UTF-8',standalone=True)
    chart_rid=doc.part.relate_to(chart_part,RT.CHART)
    p=doc.add_paragraph();r=p.add_run();drawing=OxmlElement('w:drawing');inline=OxmlElement('wp:inline')
    for k in ('distT','distB','distL','distR'):inline.set(k,'0')
    extent=OxmlElement('wp:extent');extent.set('cx',str(int(Inches(6.4))));extent.set('cy',str(int(Inches(3.6))));inline.append(extent)
    props=OxmlElement('wp:docPr');props.set('id',str(1000+index));props.set('name',block['title']);inline.append(props)
    graphic=OxmlElement('a:graphic');gd=OxmlElement('a:graphicData');gd.set('uri','http://schemas.openxmlformats.org/drawingml/2006/chart')
    ce=OxmlElement('c:chart');ce.set(qn('r:id'),chart_rid);gd.append(ce);graphic.append(gd);inline.append(graphic);drawing.append(inline);r._r.append(drawing)


def hyperlink(p,label,url):
    if not url:return p.add_run(label)
    r_id=p.part.relate_to(url,RT.HYPERLINK,is_external=True)
    h=OxmlElement('w:hyperlink');h.set(qn('r:id'),r_id)
    r=OxmlElement('w:r');pr=OxmlElement('w:rPr');color=OxmlElement('w:color');color.set(qn('w:val'),'2455A4');pr.append(color);r.append(pr)
    t=OxmlElement('w:t');t.text=label;r.append(t);h.append(r);p._p.append(h)


def style_document(doc):
    sec=doc.sections[0];sec.top_margin=Inches(.75);sec.bottom_margin=Inches(.7);sec.left_margin=Inches(.75);sec.right_margin=Inches(.75)
    sec.page_width=Inches(8.27);sec.page_height=Inches(11.69)
    for name in ['Normal','Title','Heading 1','Heading 2','Caption']:
        style=doc.styles[name];style.font.name='맑은 고딕';style._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'맑은 고딕')
        style.font.color.rgb=RGBColor.from_string('182536')
    doc.styles['Normal'].font.size=Pt(10.5);doc.styles['Normal'].paragraph_format.space_after=Pt(6)
    doc.styles['Heading 1'].font.size=Pt(15);doc.styles['Heading 1'].paragraph_format.space_before=Pt(15)
    doc.styles['Title'].font.size=Pt(23)
    for border in doc.styles['Title'].element.xpath('./w:pPr/w:pBdr'):
        border.getparent().remove(border)
    footer=sec.footer.paragraphs[0];footer.alignment=2
    footer.add_run('CI Studio  |  ')
    field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE');footer._p.append(field)


def context_line(report):
    c=report['context']
    scope='연결' if c['scope']=='CFS' else '별도'
    return f'{c["start_year"]}~{c["end_year"]}년 · {scope} · 공개 기준일 {c["as_of"]} · v{report["version"]}'


def review_label(report):
    sections=report['sections']
    reviewed=sum(bool(s.get('reviewed_at')) and not s.get('refresh_proposal') for s in sections)
    return f'검토 {reviewed}/{len(sections)}개 항목'


def word_paragraphs(doc):
    return list(doc.paragraphs)+[p for table in doc.tables for row in table.rows for cell in row.cells for p in cell.paragraphs]


def word_slot(doc,key):
    token='{{'+key+'}}'
    return next(((p,token) for p in word_paragraphs(doc) if token in p.text),None)


def move_word_blocks(doc,placeholder,start):
    if placeholder is None:
        return
    paragraph,token=placeholder
    generated=list(doc.element.body)[start-1:-1]
    parent=paragraph._p.getparent()
    remainder=paragraph.text.replace(token,'')
    pos=parent.index(paragraph._p)+bool(remainder.strip())
    for node in generated:
        parent.insert(pos,node)
        pos+=1
    if remainder.strip() or parent.tag==qn('w:tc'):
        for run in paragraph.runs:
            run.text=run.text.replace(token,'')
        if token in paragraph.text:
            paragraph.text=remainder
        if parent.tag==qn('w:tc') and parent[-1].tag!=qn('w:p'):
            parent.append(OxmlElement('w:p'))
    else:
        parent.remove(paragraph._p)


def docx_export(report):
    sources=report_sources(report)
    template=None
    if report.get('template_id'):
        with connection() as db:t=db.execute('SELECT docx_base64 FROM templates WHERE id=?',(report['template_id'],)).fetchone()
        if t and t[0]:template=base64.b64decode(t[0])
    doc=Document(io.BytesIO(template)) if template else Document()
    if not template:style_document(doc)
    doc.core_properties.title=report['title'];doc.core_properties.author='CI Studio';doc.core_properties.subject='기업조사 보고서 검토용 초안'
    c=report['context'];company_name=report['title'].replace(' 기업조사 보고서','')
    scalar={'{{company}}':company_name,'{{report_date}}':c['as_of']}
    paragraphs=word_paragraphs(doc)
    for p in paragraphs:
        for old,new in scalar.items():
            if old in p.text:
                for r in p.runs:
                    if old in r.text:r.text=r.text.replace(old,new)
                if old in p.text:p.text=p.text.replace(old,new)
    if not template:
        doc.add_heading(report['title'],0)
        doc.add_paragraph(context_line(report))
        doc.add_paragraph(review_label(report))
    chart_index=0
    source_urls={source['id']:source['url'] for source in sources}
    for section in report['sections']:
        # Fill block placeholders in place while preserving the surrounding template.
        placeholder=word_slot(doc,section['key'])
        start=len(doc.element.body)
        doc.add_heading(section['title'],1)
        if section.get('generated_as_of') and section['generated_as_of']!=c['as_of']:
            doc.add_paragraph('이 항목의 공개 기준일 '+section['generated_as_of'],'Caption')
        for b in section['blocks']:
            if b.get('title') and b['type']=='table':
                doc.add_paragraph(b['title'],'Caption')
            if b.get('description'):
                doc.add_paragraph(b['description'])
            if b['type']=='paragraph':
                p=doc.add_paragraph();p.add_run(CLASS.get(b.get('classification'),'분석')+': ').bold=True;p.add_run(b.get('text',''))
            elif b['type']=='table':
                headers=b.get('headers',[])
                if not headers:continue
                t=doc.add_table(rows=1,cols=len(headers));t.style='Table Grid'
                for i,h in enumerate(headers):t.rows[0].cells[i].text=str(h)
                trpr=t.rows[0]._tr.get_or_add_trPr();repeat=OxmlElement('w:tblHeader');trpr.append(repeat)
                for vals in b.get('rows',[]):
                    cells=t.add_row().cells
                    for i in range(len(headers)):cells[i].text=str(vals[i] if i<len(vals) else '')
                for cell in t.rows[0].cells:
                    shade=OxmlElement('w:shd');shade.set(qn('w:fill'),'EEF3F8');cell._tc.get_or_add_tcPr().append(shade)
                    for run in cell.paragraphs[0].runs:run.bold=True
            elif b['type']=='chart' and b.get('series') and b.get('categories'):
                doc.add_paragraph(b.get('title','차트'),'Caption')
                chart_index+=1;add_word_chart(doc,b,chart_index)
            if b.get('source_ids'):
                p=doc.add_paragraph(style='Caption')
                p.add_run('공시 근거 ')
                for i in sorted(set(b['source_ids'])):
                    hyperlink(p,f'[{i}]',source_urls.get(i))
                    p.add_run(' ')
        if section.get('missing'):
            doc.add_paragraph('추가 확인: '+'; '.join(section['missing']))
        if section.get('refresh_proposal'):
            doc.add_paragraph('최신 자료의 갱신 후보가 있습니다. 사용자 편집을 보존했으며 앱에서 비교·반영할 수 있습니다.')
        move_word_blocks(doc,placeholder,start)
    source_placeholder=word_slot(doc,'sources')
    source_start=len(doc.element.body)
    doc.add_heading('출처 및 계산 기준',1)
    doc.add_paragraph('수치의 산식·기준일·집계범위는 CI Studio의 저장된 근거와 연결됩니다. 원문 미확인, 추정, 해석은 확인된 사실과 구분해야 합니다.')
    for s in sources:
        p=doc.add_paragraph(f'[{s["id"]}] {s["provider"]}, ')
        hyperlink(p,s['title'],s['url'])
        p.add_run(f' / {s["source_type"]} / 기준 {s["reference_date"]} / 공개 {s["published_at"]} / {s["scope"]} / 식별 {s["external_id"] or "미확인"}')
    locations=report_locations(report)
    if locations:
        doc.add_heading('공시 표·셀 위치',2)
        for address in locations:
            doc.add_paragraph(address)
    move_word_blocks(doc,source_placeholder,source_start)
    out=io.BytesIO();doc.save(out);return out.getvalue()


def xlsx_export(report):
    wb=Workbook();ws=wb.active;ws.title='보고서'
    ws.append(['보고서',report['title'],'버전',report['version']]);ws.append([context_line(report),review_label(report)])
    for section in report['sections']:
        ws.append([]);ws.append([section['title']])
        for b in section['blocks']:
            ws.append([CLASS.get(b.get('classification'),'분석'),safe_cell(b.get('title','')),'출처',','.join(map(str,b.get('source_ids',[])))])
            if b.get('description'):ws.append([safe_cell(b['description'])])
            if b['type']=='paragraph':ws.append([safe_cell(b['text'])])
            elif b['type']=='table':
                ws.append([safe_cell(x) for x in b['headers']])
                for row in b['rows']:ws.append([safe_cell(x) for x in row])
        for missing in section.get('missing',[]):ws.append(['추가 확인',safe_cell(missing)])
    raw=wb.create_sheet('원본관측값');raw.append(['metric','fiscal_year','quarter','basis','scope','value','state','document_id','locator','method'])
    from .store import company
    c=report['context'];is_demo=bool(company(c['company_id'])['demo'])
    source_ids={s['id'] for s in report_sources(report)}
    raw['K1']='기업'
    for cid in dict.fromkeys([c['company_id'],*c.get('peer_ids',[])]):
        peer=company(cid)
        if bool(peer['demo'])!=is_demo:
            continue
        for f in facts(cid,c['as_of'],c['scope'],True,is_demo,True):
            if f['document_id'] not in source_ids or not c['start_year']-1<=f['fiscal_year']<=c['end_year']:
                continue
            raw.append([safe_cell(f[k]) for k in ['metric','fiscal_year','quarter','basis','scope','value','state','document_id','locator','method']]
                       +[safe_cell(peer['name'])])
    review=wb.create_sheet('검토 항목')
    review.append(['항목','검토 상태','공개 기준일','추가 확인'])
    for section in report['sections']:
        status='재분석 후보' if section.get('refresh_proposal') else '검토 완료' if section.get('reviewed_at') else '검토 전'
        for gap in section.get('missing') or ['']:
            review.append([safe_cell(section['title']),status,section.get('generated_as_of',c['as_of']),safe_cell(gap)])
    formula=wb.create_sheet('산식');formula.append(['지표','정의']);
    for k,v in FORMULAS.items():formula.append([k,v])
    source=wb.create_sheet('출처');source.append(['번호','기관','자료명','원문 URL','접수번호','기준일','공개일','자료유형','연결/별도'])
    for s in report_sources(report):
        source.append([safe_cell(s[k]) for k in ['id','provider','title','url','external_id','reference_date','published_at','source_type','scope']])
        if s['url']:
            source.cell(source.max_row,4).hyperlink=s['url']
            source.cell(source.max_row,4).style='Hyperlink'
    sheet_no=0
    for section in report['sections']:
        for b in section['blocks']:
            if b['type']!='chart' or not b.get('series'):continue
            sheet_no+=1;sh=wb.create_sheet(f'차트데이터{sheet_no}')
            sh.append(['기간']+[safe_cell(s['name']) for s in b['series']])
            for i,label in enumerate(b['categories']):sh.append([safe_cell(str(label))]+[s['values'][i] for s in b['series']])
            chart=LineChart() if b.get('chart_kind')=='line' else BarChart();chart.title=b.get('title','');chart.add_data(Reference(sh,min_col=2,max_col=len(b['series'])+1,min_row=1,max_row=len(b['categories'])+1),titles_from_data=True)
            chart.set_categories(Reference(sh,min_col=1,min_row=2,max_row=len(b['categories'])+1));chart.width=24;sh.add_chart(chart,'G2')
            sh.append([]);sh.append(['출처',','.join(map(str,b.get('source_ids',[])))])
    evidence=[(section['title'],b.get('title',''),cell) for section in report['sections']
              for b in section['blocks'] for cell in b.get('evidence_cells',[])]
    if evidence:
        proof=wb.create_sheet('공시 표·셀 위치')
        proof.append(['보고서 항목','표·차트','공시 항목','회계연도','공시 표시값','단위','접수번호','원문 위치','출처 번호'])
        for section,title,cell in evidence:
            proof.append([safe_cell(value) for value in (section,title,cell['label'],cell['year'],
                         cell.get('raw') if cell.get('raw') is not None else cell.get('value'),cell.get('unit'),
                         cell['receipt'],cell['locator'],cell['document_id'])])
    for sh in wb:
        sh.freeze_panes='A2';sh.auto_filter.ref=sh.dimensions
        for cell in sh[1]:cell.fill=PatternFill('solid',fgColor='193B63');cell.font=Font(color='FFFFFF',bold=True)
        for col in sh.columns:
            letter=col[0].column_letter;sh.column_dimensions[letter].width=min(65,max(14,max(len(str(c.value or '')) for c in col[:100])+2))
        for row in sh:
            for cell in row:cell.alignment=Alignment(vertical='top',wrap_text=True)
    out=io.BytesIO();wb.save(out);return out.getvalue()


def brief_sections(report):
    result=[]
    keyset={'executive_summary','financial','risks','comparison','implications'}
    for section in report['sections']:
        key=section['key']
        if key not in keyset:
            continue
        blocks=section['blocks']
        if key=='financial':
            blocks=[b for b in blocks if b['type']=='chart'][:1]
        elif key=='comparison':
            blocks=[b for b in blocks if b['type']=='chart'][:1] or [b for b in blocks if b['type']=='table'][:1]
        elif key=='risks':
            blocks=blocks[:3]
        elif key=='implications':
            blocks=blocks[:2]
        if blocks:
            result.append(section|{'blocks':blocks,'missing':section.get('missing',[])[:3]})
    return result


def pptx_export(report,brief=False):
    p=Presentation()
    p.slide_width=PInches(13.333)
    p.slide_height=PInches(7.5)
    blue=PColor.from_string('1557E8')
    ink=PColor.from_string('182536')
    def text(slide,values,y,height,size=18):
        frame=slide.shapes.add_textbox(PInches(.7),PInches(y),PInches(11.9),PInches(height)).text_frame
        frame.word_wrap=True
        for index,value in enumerate(values):
            para=frame.paragraphs[0] if index==0 else frame.add_paragraph()
            para.text=str(value)
            para.font.name='맑은 고딕'
            para.font.size=PPt(size)
            para.font.color.rgb=ink
            para.space_after=PPt(10 if size>=16 else 2)
        return frame
    def slide(title,subtitle=''):
        page=p.slides.add_slide(p.slide_layouts[6])
        title_frame=text(page,[title],.36,.62,24)
        title_frame.paragraphs[0].font.bold=True
        title_frame.paragraphs[0].font.color.rgb=blue
        if subtitle:text(page,[subtitle],1.01,.34,11)
        return page
    def proof(page,section,blocks):
        ids=sorted({ref for block in blocks for ref in block.get('source_ids',[])})
        date=section.get('generated_as_of') or report['context']['as_of']
        line='공개 기준일 '+date
        if ids:line+=' · 공시 근거 '+', '.join(f'[{i}]' for i in ids)
        text(page,[line],6.91,.32,9)

    cover=slide(report['title'])
    text(cover,['경영진 요약' if brief else '기업조사 보고서',context_line(report),review_label(report)],2.05,2.4,21)
    sections=brief_sections(report) if brief else report['sections']
    for section in sections:
        title=section['title']
        blocks=section['blocks']
        position=0
        while position<len(blocks):
            b=blocks[position]
            if b['type']=='paragraph':
                group=[]
                while position<len(blocks) and len(group)<3 and blocks[position]['type']=='paragraph':
                    next_block=blocks[position]
                    if group and sum(len(item['text']) for item in group)+len(next_block['text'])>350:
                        break
                    group.append(next_block)
                    position+=1
                for page_start in range(0,len(group),3):
                    subset=group[page_start:page_start+3]
                    if len(subset)==1 and len(subset[0]['text'])>400:
                        b=subset[0]
                        for start in range(0,len(b['text']),400):
                            page=slide(title,CLASS.get(b.get('classification'),'분석'))
                            text(page,[b['text'][start:start+400]],1.55,4.95,17)
                            proof(page,section,subset)
                    else:
                        page=slide(title)
                        text(page,[CLASS.get(x.get('classification'),'분석')+' · '+x['text'] for x in subset],1.45,5.1,17)
                        proof(page,section,subset)
                continue
            if b['type']=='table':
                headers=b.get('headers',[])
                data=b.get('rows',[])
                if headers and data:
                    row_count=6 if max((len(str(value)) for row in data for value in row),default=0)>60 else 9
                    for offset in range(0,len(data),row_count):
                        chunk=data[offset:offset+row_count]
                        subtitle=b.get('title','표')+(' · 계속' if offset else '')
                        page=slide(title,subtitle)
                        grid=page.shapes.add_table(len(chunk)+1,len(headers),PInches(.7),PInches(1.55),
                            PInches(11.9),PInches(min(4.95,.44*(len(chunk)+1)))).table
                        for ri,row in enumerate([headers,*chunk]):
                            for ci,cell in enumerate(row[:len(headers)]):
                                target=grid.cell(ri,ci)
                                target.text=str(cell)
                                target.text_frame.word_wrap=True
                                for para in target.text_frame.paragraphs:
                                    para.font.name='맑은 고딕'
                                    para.font.size=PPt(10 if len(headers)>8 else 12)
                        proof(page,section,[b])
            elif b['type']=='chart' and b.get('series'):
                page=slide(title,b.get('title','차트'))
                data=CategoryChartData()
                data.categories=b['categories']
                for series in b['series']:
                    data.add_series(series['name'],series['values'])
                figure=page.shapes.add_chart(chart_type(b),PInches(.7),PInches(1.45),PInches(11.9),PInches(5.15),data).chart
                figure.has_legend=len(b['series'])>1
                proof(page,section,[b])
            position+=1
        if section.get('missing') and not brief:
            for start in range(0,len(section['missing']),8):
                page=slide(title,'추가 확인')
                text(page,section['missing'][start:start+8],1.55,5.1,15)
    used={ref for section in sections for block in section['blocks'] for ref in block.get('source_ids',[])}
    sources=[source for source in report_sources(report) if source['id'] in used]
    for start in range(0,len(sources),6):
        page=slide('공시 출처')
        for offset,source in enumerate(sources[start:start+6]):
            frame=text(page,[f'[{source["id"]}] {source["title"]} · {source["published_at"][:10]}'],
                       1.38+.79*offset,.64,13)
            if source['url']:frame.paragraphs[0].runs[0].hyperlink.address=source['url']
    if not brief:
        addresses=report_locations(report)
        for start in range(0,len(addresses),10):
            page=slide('공시 표·셀 위치')
            text(page,addresses[start:start+10],1.38,5.3,10)
    out=io.BytesIO()
    p.save(out)
    return out.getvalue()


def pdf_line(block,fontname):
    from reportlab.graphics.shapes import Circle, Drawing, Line, String
    from reportlab.lib.colors import HexColor

    width,height=480,186
    drawing=Drawing(width,height)
    values=[value for s in block['series'] for value in s['values'] if value is not None]
    low=min([0,*values]);high=max([0,*values])
    spread=high-low or 1
    left,right,bottom,top=60,464,37,146
    step=(right-left)/max(1,len(block['categories'])-1)
    for i in range(5):
        value=low+spread*i/4
        y=bottom+(top-bottom)*i/4
        drawing.add(Line(left,y,right,y,strokeColor=HexColor('#D9DDE3')))
        drawing.add(String(left-5,y-3,f'{value:,.0f}',fontName=fontname,fontSize=8,textAnchor='end'))
    for index,label in enumerate(block['categories']):
        drawing.add(String(left+index*step,bottom-13,str(label),fontName=fontname,fontSize=8,textAnchor='middle'))
    palette=['#1557E8','#128581','#BE7A20','#913FA4','#B45677','#566B8A']
    for index,series in enumerate(block['series']):
        color=HexColor(palette[index%len(palette)])
        previous=None
        for col,value in enumerate(series['values']):
            if value is None:
                previous=None
                continue
            x=left+col*step;y=bottom+(value-low)/spread*(top-bottom)
            if previous:drawing.add(Line(*previous,x,y,strokeColor=color,strokeWidth=2))
            drawing.add(Circle(x,y,2,fillColor=color,strokeColor=color))
            previous=(x,y)
        drawing.add(String(left+(index%3)*132,170-(index//3)*14,series['name'],
                           fontName=fontname,fontSize=8,fillColor=color))
    return drawing


def pdf_export(report):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle,KeepTogether
    from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.graphics.shapes import Drawing
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    font=Path(__file__).parent/'assets'/'NanumGothic.ttf'
    if font.exists():
        if 'CIKorean' not in pdfmetrics.getRegisteredFontNames():pdfmetrics.registerFont(TTFont('CIKorean',str(font)))
        fontname='CIKorean'
    else:
        fontname='HYSMyeongJo-Medium'
        if fontname not in pdfmetrics.getRegisteredFontNames():pdfmetrics.registerFont(UnicodeCIDFont(fontname))
    styles=getSampleStyleSheet();body=ParagraphStyle('BodyKR',fontName=fontname,fontSize=9.5,leading=15,wordWrap='CJK',spaceAfter=7)
    heading=ParagraphStyle('HeadKR',parent=body,fontSize=15,leading=21,spaceBefore=16,spaceAfter=9,keepWithNext=True)
    def para(text,style=body):return Paragraph(escape(str(text)).replace('\n','<br/>'),style)
    flow=[para(report['title'],heading),para(context_line(report)),para(review_label(report))]
    for section in report['sections']:
        flow.append(para(section['title'],heading))
        if section.get('generated_as_of') and section['generated_as_of']!=report['context']['as_of']:
            flow.append(para('이 항목의 공개 기준일 '+section['generated_as_of']))
        for b in section['blocks']:
            if b.get('title') and b['type']=='table':flow.append(para(b['title']))
            if b.get('description'):flow.append(para(b['description']))
            if b['type']=='paragraph':flow.append(para(CLASS.get(b.get('classification'),'분석')+': '+b['text']))
            elif b['type']=='table' and b.get('headers'):
                grid=[[para(x) for x in b['headers']]]+[[para(row[i] if i<len(row) else '') for i in range(len(b['headers']))] for row in b.get('rows',[])]
                table=Table(grid,colWidths=[499/len(b['headers'])]*len(b['headers']),repeatRows=1,hAlign='LEFT')
                table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#EEF3F8')),('GRID',(0,0),(-1,-1),.3,colors.HexColor('#D9DDE3')),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),6),('RIGHTPADDING',(0,0),(-1,-1),6)]));flow.append(table);flow.append(Spacer(1,8))
            elif b['type']=='chart' and b.get('series') and b.get('chart_kind')=='line':
                flow.append(para(b.get('title','차트')))
                flow.append(pdf_line(b,fontname))
            elif b['type']=='chart' and b.get('series'):
                # Missing points omitted rather than plotted as zero.
                indices=[i for i in range(len(b['categories'])) if all(s['values'][i] is not None for s in b['series'])]
                if indices:
                    d=Drawing(490,190);chart=VerticalBarChart();chart.x=50;chart.y=30;chart.width=420;chart.height=145
                    chart.data=[[s['values'][i] for i in indices] for s in b['series']];chart.categoryAxis.categoryNames=[str(b['categories'][i]) for i in indices]
                    chart.categoryAxis.labels.fontName=fontname;chart.categoryAxis.labels.fontSize=8
                    d.add(chart);flow.append(para(b.get('title','차트')));flow.append(d)
                else:flow.append(para('차트: 비교 가능한 수치가 부족합니다.'))
            if b.get('source_ids'):flow.append(para('근거: '+','.join(f'[{i}]' for i in sorted(set(b['source_ids'])))))
        if section.get('missing'):flow.append(para('추가 확인: '+'; '.join(section['missing'])))
    flow.append(para('출처',heading))
    for s in report_sources(report):
        text=f'[{s["id"]}] {s["provider"]}, {s["title"]}, {s["reference_date"]}, 공개 {s["published_at"]}, {s["scope"]}'
        flow.append(para(text))
        if s['url']:flow.append(Paragraph(f'<link href="{escape(s["url"],quote=True)}">{escape(s["url"])}</link>',body))
    locations=report_locations(report)
    if locations:
        flow.append(para('공시 표·셀 위치',heading))
        flow.extend(para(address) for address in locations)
    out=io.BytesIO();SimpleDocTemplate(out,pagesize=A4,leftMargin=48,rightMargin=48,topMargin=42,bottomMargin=42).build(flow)
    return out.getvalue()


def export_report(report,kind,brief=False):
    if kind=='pptx':return pptx_export(report,brief=brief)
    return {'docx':docx_export,'xlsx':xlsx_export,'pdf':pdf_export}[kind](report)
