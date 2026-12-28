"""Confirmed credit disclosures, as published by the issuer or exchange in DART."""

import re
from datetime import date
from decimal import Decimal

from lxml import html

TITLES = {
    '회생절차개시신청': ('rehabilitation', '회생절차 개시 신청'),
    '파산신청': ('bankruptcy', '파산 신청'),
    '파산절차개시신청': ('bankruptcy', '파산 신청'),
    '사채원리금미지급발생': ('default', '사채 원리금 미지급 발생'),
    '대출원리금연체사실발생': ('default', '대출 원리금 연체 발생'),
    '부도발생': ('default', '부도 발생'),
    '상장채권기한의이익상실': ('acceleration', '상장채권 기한의 이익 상실'),
    '상장채권관련기타주요사항': ('bond_notice', '상장채권 관련 기타 주요사항'),
}
OUTCOME_TYPES = {'rehabilitation', 'default', 'bankruptcy'}
ROW_LABELS = {
    'bankruptcy': ('신청일자','신청일','파산신청일'),
    'rehabilitation': ('신청일자', '신청일', '회생절차개시신청일'),
    'default': ('미지급발생일자', '미지급발생일', '부도발생일자', '부도발생일', '연체발생일자', '연체발생일'),
    'acceleration': ('기한이익상실일', '기한의이익상실일'),
    'bond_notice': ('결정(확인)일자', '결정(확인)일'),
}


def classify(title):
    title=re.sub(r'\s|\[(?:기재정정|첨부정정|첨부추가)\]', '', title)
    title=re.sub(r'^주요사항보고서\((.+)\)$', r'\1', title)
    # Exchange disclosures may append the explicitly identified bond round.
    title=re.sub(r'\(제?\d{1,4}회(?:차)?\)$','',title)
    return TITLES.get(title)


PARSER_VERSION=5


def row_heading(text):
    return re.sub(r'^\d+[.]|\s', '', text)


def won(text):
    text=re.sub(r'\s+','',text).removesuffix('원')
    if not re.fullmatch(r'(?:\d{1,3}(?:,\d{3})+|\d+)',text):
        return None
    return int(text.replace(',',''))


def missed_payment(root):
    metrics={'원금(원)':'unpaid_principal','이자(원)':'unpaid_interest','합계(원)':'unpaid_total'}
    totals={}
    instruments=[]
    detail={}
    for table in root.xpath('//table'):
        rows=[[row_heading(' '.join(cell.itertext())) if n==0 else re.sub(r'\s+','',' '.join(cell.itertext()))
               for n,cell in enumerate(row.xpath('./th|./td|./te'))] for row in table.xpath('.//tr')]
        if any('미지급금액' in row for row in rows) and any('미지급발생일자' in row for row in rows):
            for row in rows:
                if len(row)>1 and row[-2] in metrics:
                    amount=won(row[-1])
                    if amount is not None:
                        totals[metrics[row[-2]]]=amount
        if not any({'사채종류','발행회차','권면(전자등록)총액(원)'}<=set(row) for row in rows):
            continue
        for row in rows:
            if len(row)!=9 or not row[1].isdigit() or '사채' not in row[0]:
                continue
            face,principal,interest,total=[won(row[i]) for i in (2,5,6,7)]
            if None in (face,principal,interest,total) or principal+interest!=total:
                continue
            instruments.append({'round':int(row[1]),'instrument':'전환사채(CB)' if '전환사채' in row[0] else '신주인수권부사채(BW)' if '신주인수권부사채' in row[0] else '교환사채(EB)' if '교환사채' in row[0] else '사채',
                                'face_value':face,'unpaid_principal':principal,'unpaid_interest':interest,'unpaid_total':total})
    if len(totals)==3 and totals['unpaid_principal']+totals['unpaid_interest']==totals['unpaid_total']:
        detail.update(totals)
    if instruments:
        detail['instruments']=instruments
        if 'unpaid_total' not in detail and len(instruments)==1:
            detail.update({key:instruments[0][key] for key in metrics.values()})
    return detail


def detail_for(kind,label,root,rows):
    if label=='사채 원리금 미지급 발생':
        detail=missed_payment(root)
        reason=rows.get('미지급사유및대책') or rows.get('미지급사유')
        if reason:
            clean=re.split(r'\s*-?\s*대책\s*:',reason,maxsplit=1)[0]
            detail['cause']=re.sub(r'^\s*-?\s*미지급\s*사유\s*:\s*','',clean)[:600]
        return detail
    detail={}
    if kind in ('acceleration','bond_notice'):
        bond=re.search(r'(\d{1,4})\s*(CB|BW|EB)\b',rows.get('상장채권명',''),re.I)
        if bond:
            detail.update(bond_round=int(bond[1]),instrument={'CB':'전환사채(CB)','BW':'신주인수권부사채(BW)','EB':'교환사채(EB)'}[bond[2].upper()])
    if kind=='acceleration':
        balance=won(rows.get('상장잔액(원)',rows.get('상장잔액','')))
        if balance is not None:
            detail['listed_balance']=balance
        reason=rows.get('기한이익상실사유') or rows.get('기한의이익상실사유')
        if reason:
            detail['cause']=reason[:600]
        clause=rows.get('기한이익상실근거') or rows.get('기한의이익상실근거') or rows.get('기한이익상실관련계약조항')
        if clause:detail['trigger_clause']=clause[:800]
    if kind in ('rehabilitation','bankruptcy'):
        reason=rows.get('신청사유') or rows.get('신청이유')
        if reason:detail['cause']=reason[:600]
    if kind=='bond_notice':
        terms=rows.get('주요내용','')
        payment=re.findall(r'금\s*([0-9,]+(?:\.[0-9]+)?)\s*억\s*원\s*규모\s*(?:전환사채\s*)?매입',terms)
        if len(set(payment))==1:
            detail['purchase_obligation']=int(Decimal(payment[0].replace(',',''))*100_000_000)
    return detail


def parse(title, body):
    event=classify(title)
    if not event:
        return None
    kind, label=event
    event_date=None
    locator='DART 공시 목록의 보고서명'
    evidence=None
    detail={}
    if body:
        root=html.fromstring(body,parser=html.HTMLParser(no_network=True))
        tree=root.getroottree()
        rows={}
        for row in root.xpath('//tr'):
            cells=[' '.join(' '.join(cell.itertext()).split()) for cell in row.xpath('./th|./td|./te')]
            for pos,cell in enumerate(cells[:-1]):
                heading=row_heading(cell)
                rows[heading]=cells[pos+1]
                if heading not in ROW_LABELS[kind]:
                    continue
                match=re.search(r'(20\d{2})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})',cells[pos+1])
                if match:
                    try:
                        event_date=date(*map(int,match.groups())).isoformat()
                        locator=tree.getpath(row)
                    except ValueError:
                        pass
        detail=detail_for(kind,label,root,rows)
        if kind=='bond_notice':
            for cell in root.xpath('//*[self::td or self::te][not(.//td or .//te)]'):
                sentence=' '.join(' '.join(cell.itertext()).split())
                match=re.search(r'[^.。]{0,180}?(?:장내\s*)?매입\s*의무를\s*이행하지\s*못(?:하였|했)습니다',sentence)
                if match:
                    evidence=match[0].strip()
                    locator=tree.getpath(cell)
                    break
    if kind=='bond_notice':
        if not evidence:
            return None
        kind, label='covenant_breach','채권 매입 의무 미이행 공시'
    return {'event_type':kind,'title':label,'occurred_at':event_date,
            'locator':locator,'evidence':evidence,'debt_details':detail,'parser_version':PARSER_VERSION}


def debt_rows(event):
    detail=event.get('debt_details',{})
    rows=[]
    for item in detail.get('instruments',[]):
        name=f"제{item['round']}회 {item['instrument']}"
        rows.append([name+' 발행 권면총액',f"{item['face_value']/100_000_000:,.2f}억원"])
    if detail.get('bond_round'):
        rows.append(['대상 사채',f"제{detail['bond_round']}회 {detail['instrument']}"])
    for key,name in (('unpaid_principal','미지급 원금'),('unpaid_interest','미지급 이자'),
                     ('unpaid_total','미지급 원리금 합계'),('listed_balance','공시 상장잔액'),
                     ('purchase_obligation','해당 연도 매입 의무액')):
        if detail.get(key) is not None:
            rows.append([name,f"{detail[key]/100_000_000:,.2f}억원"])
    if detail.get('cause'):
        rows.append(['공시 사유',detail['cause']])
    return rows


def confirmed(records):
    eligible=[record for record in records if record['category']=='event' and record['state']=='확인'
              and record['source_type'] in ('기업 공시','공공기관 공식 데이터')
              and record['payload'].get('event_type') in OUTCOME_TYPES|{'acceleration','covenant_breach'}]
    seen=set()
    current=[]
    for record in reversed(eligible):
        event=record['payload']
        instruments=event.get('debt_details',{}).get('instruments',[])
        if event['event_type']=='default' and event.get('occurred_at') and instruments:
            key=(event['occurred_at'],tuple(sorted((item['round'],item['instrument']) for item in instruments)))
            if key in seen:
                continue
            seen.add(key)
        current.append(record)
    return list(reversed(current))

