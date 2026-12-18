"""Confirmed credit disclosures, as published by the issuer or exchange in DART."""

import re
from datetime import date

from lxml import html

TITLES = {
    '회생절차개시신청': ('rehabilitation', '회생절차 개시 신청'),
    '사채원리금미지급발생': ('default', '사채 원리금 미지급 발생'),
    '대출원리금연체사실발생': ('default', '대출 원리금 연체 발생'),
    '부도발생': ('default', '부도 발생'),
    '상장채권기한의이익상실': ('acceleration', '상장채권 기한의 이익 상실'),
    '상장채권관련기타주요사항': ('bond_notice', '상장채권 관련 기타 주요사항'),
}
OUTCOME_TYPES = {'rehabilitation', 'default'}
ROW_LABELS = {
    'rehabilitation': ('신청일자', '신청일', '회생절차개시신청일'),
    'default': ('미지급발생일자', '미지급발생일', '부도발생일자', '부도발생일', '연체발생일자', '연체발생일'),
    'acceleration': ('기한이익상실일', '기한의이익상실일'),
    'bond_notice': ('결정(확인)일자', '결정(확인)일'),
}


def classify(title):
    title=re.sub(r'\s|\[(?:기재정정|첨부정정|첨부추가)\]', '', title)
    title=re.sub(r'^주요사항보고서\((.+)\)$', r'\1', title)
    return TITLES.get(title)


def parse(title, body):
    event=classify(title)
    if not event:
        return None
    kind, label=event
    event_date=None
    locator='DART 공시 목록의 보고서명'
    evidence=None
    if body:
        root=html.fromstring(body,parser=html.HTMLParser(no_network=True))
        tree=root.getroottree()
        for row in root.xpath('//tr'):
            cells=[' '.join(' '.join(cell.itertext()).split()) for cell in row.xpath('./th|./td')]
            for pos,cell in enumerate(cells[:-1]):
                heading=re.sub(r'^\d+[.]|\s', '', cell)
                if heading not in ROW_LABELS[kind]:
                    continue
                match=re.search(r'(20\d{2})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})',cells[pos+1])
                if match:
                    try:
                        event_date=date(*map(int,match.groups())).isoformat()
                        locator=tree.getpath(row)
                    except ValueError:
                        pass
        if kind=='bond_notice':
            for cell in root.xpath('//td[not(.//td)]'):
                sentence=' '.join(' '.join(cell.itertext()).split())
                match=re.search(r'[^.。]{0,130}?(?:장내\s*)?매입\s*의무를\s*이행하지\s*못(?:하였|했)습니다',sentence)
                if match:
                    evidence=match[0].strip()
                    locator=tree.getpath(cell)
                    break
    if kind=='bond_notice':
        if not evidence:
            return None
        kind, label='covenant_breach','채권 매입 의무 미이행 공시'
    return {'event_type':kind,'title':label,'occurred_at':event_date,
            'locator':locator,'evidence':evidence}


def confirmed(records):
    return [record for record in records if record['category']=='event' and record['state']=='확인'
            and record['source_type'] in ('기업 공시','공공기관 공식 데이터')
            and record['payload'].get('event_type') in OUTCOME_TYPES|{'acceleration','covenant_breach'}]
