"""Editable OOXML reports. Charts have embedded workbook data in Word and PPT."""
import base64,copy,io,json,re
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
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches as PInches,Pt as PPt
from openpyxl import Workbook
from openpyxl.chart import BarChart,Reference
from openpyxl.styles import Font,PatternFill,Alignment
from .db import connection,rows
from .store import facts
from .finance import FORMULAS

CLASS={'fact':'확인된 사실','calculated':'산출','estimate':'추정','interpretation':'분석 해석','implication':'경영 시사점','user_edit':'사용자 편집','extracted':'추출 (원문 검토 전)'}
MIMES={'docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
 'xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
 'pptx':'application/vnd.openxmlformats-officedocument.presentationml.presentation','pdf':'application/pdf'}


def safe_cell(v):
    if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')):return "'"+v
    return v


def report_sources(report):
    ids=report['source_ids']
    if not ids:return []
    with connection() as db:
        return rows(db,f"SELECT id,provider,title,url,external_id,reference_date,published_at,source_type,scope FROM documents WHERE id IN ({','.join('?' for _ in ids)}) ORDER BY id",ids)


def chart_object(block):
    p=Presentation();slide=p.slides.add_slide(p.slide_layouts[6]);data=CategoryChartData()
    data.categories=[str(x) for x in block['categories']]
    for s in block['series']:data.add_series(s['name'],s['values'])
    chart=slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,PInches(.7),PInches(1),PInches(8),PInches(4.7),data).chart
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
    paragraphs=list(doc.paragraphs)+[p for t in doc.tables for row in t.rows for cell in row.cells for p in cell.paragraphs]
    for p in paragraphs:
        for old,new in scalar.items():
            if old in p.text:
                for r in p.runs:
                    if old in r.text:r.text=r.text.replace(old,new)
                if old in p.text:p.text=p.text.replace(old,new)
    if not template:
        doc.add_heading(report['title'],0)
        doc.add_paragraph(f'{c["start_year"]}~{c["end_year"]}년 / '+('연결' if c['scope']=='CFS' else '별도')+f' / 공개 기준 {c["as_of"]}')
        doc.add_paragraph(f'검토용 초안  v{report["version"]}  |  AI 자동 조사 연결 대기; 근거 기반 규칙 초안')
    chart_index=0
    for section in report['sections']:
        # Fill block placeholders in place while preserving the surrounding template.
        placeholder=next((p for p in doc.paragraphs if '{{'+section['key']+'}}' in p.text),None)
        start=len(doc.element.body)
        doc.add_heading(section['title'],1)
        for b in section['blocks']:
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
                p=doc.add_paragraph('근거: '+', '.join(f'[{i}]' for i in sorted(set(b['source_ids']))))
                for run in p.runs:run.font.size=Pt(8)
        if section.get('missing'):
            doc.add_paragraph('추가 확인: '+'; '.join(section['missing']))
        if section.get('refresh_proposal'):
            doc.add_paragraph('최신 자료의 갱신 후보가 있습니다. 사용자 편집을 보존했으며 앱에서 비교·반영할 수 있습니다.')
        if placeholder is not None:
            generated=list(doc.element.body)[start-1:-1] # body has trailing sectPr
            parent=placeholder._p.getparent();pos=parent.index(placeholder._p)
            for node in generated:
                parent.insert(pos,node);pos+=1
            parent.remove(placeholder._p)
    source_placeholder=next((p for p in doc.paragraphs if '{{sources}}' in p.text),None)
    source_start=len(doc.element.body)
    doc.add_heading('출처 및 계산 기준',1)
    doc.add_paragraph('수치의 산식·기준일·집계범위는 CI Studio의 저장된 근거와 연결됩니다. 원문 미확인, 추정, 해석은 확인된 사실과 구분해야 합니다.')
    for s in sources:
        p=doc.add_paragraph(f'[{s["id"]}] {s["provider"]}, ')
        hyperlink(p,s['title'],s['url'])
        p.add_run(f' / {s["source_type"]} / 기준 {s["reference_date"]} / 공개 {s["published_at"]} / {s["scope"]} / 식별 {s["external_id"] or "미확인"}')
    if source_placeholder is not None:
        generated=list(doc.element.body)[source_start-1:-1]
        parent=source_placeholder._p.getparent();pos=parent.index(source_placeholder._p)
        for node in generated:
            parent.insert(pos,node);pos+=1
        parent.remove(source_placeholder._p)
    out=io.BytesIO();doc.save(out);return out.getvalue()


def xlsx_export(report):
    wb=Workbook();ws=wb.active;ws.title='보고서'
    ws.append(['보고서',report['title'],'버전',report['version']]);ws.append(['기준',json.dumps(report['context'],ensure_ascii=False)])
    for section in report['sections']:
        ws.append([]);ws.append([section['title']])
        for b in section['blocks']:
            ws.append([CLASS.get(b.get('classification'),'분석'),'출처',','.join(map(str,b.get('source_ids',[])))])
            if b['type']=='paragraph':ws.append([safe_cell(b['text'])])
            elif b['type']=='table':
                ws.append([safe_cell(x) for x in b['headers']])
                for row in b['rows']:ws.append([safe_cell(x) for x in row])
        for missing in section.get('missing',[]):ws.append(['추가 확인',safe_cell(missing)])
    raw=wb.create_sheet('원본관측값');raw.append(['metric','fiscal_year','quarter','basis','scope','value','state','document_id','locator','method'])
    from .store import company
    c=report['context'];is_demo=bool(company(c['company_id'])['demo'])
    for f in facts(c['company_id'],c['as_of'],c['scope'],c['exclude_news'],is_demo):
        raw.append([safe_cell(f[k]) for k in ['metric','fiscal_year','quarter','basis','scope','value','state','document_id','locator','method']])
    formula=wb.create_sheet('산식');formula.append(['지표','정의']);
    for k,v in FORMULAS.items():formula.append([k,v])
    source=wb.create_sheet('출처');source.append(['번호','기관','자료명','원문 URL','접수번호','기준일','공개일','자료유형','연결/별도'])
    for s in report_sources(report):
        source.append([safe_cell(s[k]) for k in ['id','provider','title','url','external_id','reference_date','published_at','source_type','scope']])
        if s['url']:source.cell(source.max_row,4).hyperlink=s['url']
    sheet_no=0
    for section in report['sections']:
        for b in section['blocks']:
            if b['type']!='chart' or not b.get('series'):continue
            sheet_no+=1;sh=wb.create_sheet(f'차트데이터{sheet_no}')
            sh.append(['기간']+[safe_cell(s['name']) for s in b['series']])
            for i,label in enumerate(b['categories']):sh.append([safe_cell(str(label))]+[s['values'][i] for s in b['series']])
            chart=BarChart();chart.title=b.get('title','');chart.add_data(Reference(sh,min_col=2,max_col=len(b['series'])+1,min_row=1,max_row=len(b['categories'])+1),titles_from_data=True)
            chart.set_categories(Reference(sh,min_col=1,min_row=2,max_row=len(b['categories'])+1));chart.width=24;sh.add_chart(chart,'G2')
            sh.append([]);sh.append(['출처',','.join(map(str,b.get('source_ids',[])))])
    for sh in wb:
        sh.freeze_panes='A2';sh.auto_filter.ref=sh.dimensions
        for cell in sh[1]:cell.fill=PatternFill('solid',fgColor='193B63');cell.font=Font(color='FFFFFF',bold=True)
        for col in sh.columns:
            letter=col[0].column_letter;sh.column_dimensions[letter].width=min(65,max(14,max(len(str(c.value or '')) for c in col[:100])+2))
        for row in sh:
            for cell in row:cell.alignment=Alignment(vertical='top',wrap_text=True)
    out=io.BytesIO();wb.save(out);return out.getvalue()


def pptx_export(report):
    p=Presentation();p.slide_width=PInches(13.333);p.slide_height=PInches(7.5)
    def slide(title):
        s=p.slides.add_slide(p.slide_layouts[6]);shape=s.shapes.add_textbox(PInches(.6),PInches(.35),PInches(12.1),PInches(.7))
        para=shape.text_frame.paragraphs[0];para.text=title;para.font.name='맑은 고딕';para.font.size=PPt(25);para.font.bold=True
        return s
    s=slide(report['title']);box=s.shapes.add_textbox(PInches(.8),PInches(2),PInches(11.7),PInches(3));box.text_frame.text=f'{report["context"]["start_year"]}~{report["context"]["end_year"]}년\n공개 기준 {report["context"]["as_of"]}\n검토용 초안 v{report["version"]}'
    for section in report['sections']:
        for b in section['blocks']:
            s=slide(section['title'])
            if b['type']=='paragraph':
                box=s.shapes.add_textbox(PInches(.7),PInches(1.4),PInches(11.9),PInches(4.8));tf=box.text_frame;tf.word_wrap=True
                tf.text=CLASS.get(b.get('classification'),'분석')+'\n'+b['text']
                for para in tf.paragraphs:para.font.name='맑은 고딕';para.font.size=PPt(20)
            elif b['type']=='table':
                headers=b.get('headers',[]);data=b.get('rows',[])
                chunks=[data[i:i+9] for i in range(0,len(data),9)] or [[]]
                for ci,chunk in enumerate(chunks):
                    if ci:s=slide(section['title']+' (계속)')
                    t=s.shapes.add_table(len(chunk)+1,len(headers),PInches(.6),PInches(1.3),PInches(12.1),PInches(min(4.9,.45*(len(chunk)+1)))).table
                    for j,h in enumerate(headers):t.cell(0,j).text=str(h)
                    for i,row in enumerate(chunk,1):
                        for j in range(len(headers)):t.cell(i,j).text=str(row[j] if j<len(row) else '')
                    for row in t.rows:
                        for cell in row.cells:
                            for para in cell.text_frame.paragraphs:para.font.name='맑은 고딕';para.font.size=PPt(12)
            elif b['type']=='chart' and b.get('series'):
                data=CategoryChartData();data.categories=b['categories']
                for series in b['series']:data.add_series(series['name'],series['values'])
                chart=s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,PInches(.7),PInches(1.3),PInches(11.9),PInches(5),data).chart;chart.has_legend=True
            foot=s.shapes.add_textbox(PInches(.7),PInches(6.7),PInches(11.9),PInches(.4));foot.text_frame.text='근거 '+','.join(f'[{i}]' for i in b.get('source_ids',[]))+' / '+report['context']['as_of']
            for para in foot.text_frame.paragraphs:para.font.size=PPt(10)
        if section.get('missing'):
            s=slide(section['title']+' / 추가 확인');box=s.shapes.add_textbox(PInches(.7),PInches(1.4),PInches(11.9),PInches(5));box.text_frame.word_wrap=True;box.text_frame.text='\n'.join(section['missing'])
    for source in report_sources(report):
        s=slide('출처 '+str(source['id']));box=s.shapes.add_textbox(PInches(.7),PInches(1.4),PInches(11.9),PInches(5));tf=box.text_frame;tf.word_wrap=True
        tf.text=f'{source["provider"]}\n{source["title"]}\n{source["published_at"]}\n{source["scope"]}'
        para=tf.add_paragraph();run=para.add_run();run.text=source['url'];run.hyperlink.address=source['url']
    out=io.BytesIO();p.save(out);return out.getvalue()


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
    flow=[para(report['title'],heading),para('공개 기준 '+report['context']['as_of']+f' / 검토용 초안 v{report["version"]}')]
    for section in report['sections']:
        flow.append(para(section['title'],heading))
        for b in section['blocks']:
            if b['type']=='paragraph':flow.append(para(CLASS.get(b.get('classification'),'분석')+': '+b['text']))
            elif b['type']=='table' and b.get('headers'):
                grid=[[para(x) for x in b['headers']]]+[[para(row[i] if i<len(row) else '') for i in range(len(b['headers']))] for row in b.get('rows',[])]
                table=Table(grid,colWidths=[499/len(b['headers'])]*len(b['headers']),repeatRows=1,hAlign='LEFT')
                table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#EEF3F8')),('GRID',(0,0),(-1,-1),.3,colors.HexColor('#D9DDE3')),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),6),('RIGHTPADDING',(0,0),(-1,-1),6)]));flow.append(table);flow.append(Spacer(1,8))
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
    out=io.BytesIO();SimpleDocTemplate(out,pagesize=A4,leftMargin=48,rightMargin=48,topMargin=42,bottomMargin=42).build(flow)
    return out.getvalue()


def export_report(report,kind):
    return {'docx':docx_export,'xlsx':xlsx_export,'pptx':pptx_export,'pdf':pdf_export}[kind](report)
