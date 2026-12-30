"""Common-basis corporate benchmarking of published annual facts."""

from collections import defaultdict
from statistics import median
from unicodedata import normalize

from .finance import DAYS, FORMULAS, LABELS, PERCENT

# metric inputs in the current year, followed by the opening-balance inputs.
BASE_INPUTS = {
    'revenue':('revenue',),
    'operating_profit':('operating_profit',),
    'operating_margin':('operating_profit','revenue'),
    'cfo':('cfo',),
    'cfo_margin':('cfo','revenue'),
    'capex':('capex','capex_ppe','capex_intangible'),
    'capex_ratio':('capex','capex_ppe','capex_intangible','revenue'),
    'fcf':('cfo','capex','capex_ppe','capex_intangible'),
    'dso':('receivables','revenue'),
    'dio':('inventory','cogs'),
    'dpo':('payables','cogs'),
    'ccc':('receivables','inventory','payables','cogs','revenue'),
}
OPENING_INPUTS = {'dso':('receivables',),'dio':('inventory',),'dpo':('payables',),
                  'ccc':('receivables','inventory','payables')}
INDICATORS = {key:{'label':LABELS[key],'unit':'%' if key in PERCENT else '일' if key in DAYS else '원',
              'definition':FORMULAS.get(key,'연간 손익·현금흐름표 공시값')} for key in BASE_INPUTS} | {
    'official_rd_ratio':{'label':'매출 대비 공시 연구개발비','unit':'%',
                         'definition':'사업보고서 연구개발비 총계 ÷ 선택 범위 재무제표 매출액. 공시 비율 대조.'},
    'export_sales_share':{'label':'수출 매출 비중','unit':'%',
                         'definition':'기업이 구분하여 공시한 수출 매출 ÷ 동일 범위 재무제표 매출액. 내수·수출 합계 검증.'},
}
MISSING = {
    'official_rd_ratio':'공시 연구개발비 총계·비율을 재무제표 매출액과 대조할 수 없음',
    'export_sales_share':'내수·수출 합계와 선택 범위 재무제표 매출액을 대조할 수 없음',
}


def financial_series(reports, detail, source):
    business={item['year']:item for item in detail['business_metrics']}
    operations={item['year']:item for item in detail['operations']}
    output=[]
    for year,fin in reports.items():
        values={}
        for key,inputs in BASE_INPUTS.items():
            if fin[key] is None:
                continue
            refs=[ref for item in inputs for ref in source(item,year)]
            refs.extend(ref for item in OPENING_INPUTS.get(key,()) for ref in source(item,year-1))
            if refs:
                values[key]={'value':fin[key],'evidence_ids':list(dict.fromkeys(refs))}
        op=operations[year]
        if op['rd_ratio_verified']:
            values['official_rd_ratio']=op['rd']['rd_ratio']
        mix=business[year]['sales_mix']
        if mix:
            values['export_sales_share']={'value':mix['share'],
                'evidence_ids':mix['exports']['evidence_ids']+mix['domestic']['evidence_ids']+mix['total']['evidence_ids']}
        output.append({'year':year,'metrics':values,
                       'discontinued':fin['discontinued_income'] not in (None,0)})
    return output


def driving_changes(analysis):
    """Use verified same-filing revenue changes. Report factual contribution amounts."""
    results={}
    for group in analysis['business']:
        if group['key'] not in ('product','segment'):
            continue
        for bridge in group['bridges']:
            meaningful=[row for row in bridge['effects'] if row['name']!='내부거래 조정' and row['value']!=0]
            if not meaningful:
                continue
            increases=[row for row in meaningful if row['value']>0]
            decreases=[row for row in meaningful if row['value']<0]
            if bridge['year'] not in results or group['key']=='segment':
                results[bridge['year']]={'classification':group['label'],'total_change':bridge['change'],
                    'increase':max(increases,key=lambda p:p['value'],default=None),
                    'decrease':min(decreases,key=lambda p:p['value'],default=None),
                    'evidence_ids':bridge['evidence_ids']}
    return results


def comparable_operations(companies, year):
    # Source labels and methodology must agree. Site aggregates and ratios
    # with an unspecified denominator are displayed as separate disclosures.
    groups=defaultdict(dict)
    for company in companies:
        ops=next((row for row in company['operations'] if row['year']==year),None)
        if not ops:
            continue
        for row in ops['production']:
            if row['basis']!='생산량 ÷ 생산능력' or row.get('item_kind') not in ('품목','제품') or row.get('site') or '불일치' in row.get('status','') or row.get('total'):
                continue
            label=' '.join(normalize('NFKC',row['product']).casefold().split())
            if '등' in label or ' 외' in label or label in ('chemical','케미칼','기타','합계'):
                continue
            ident=(label,row['metric'],row['basis'],row['unit'])
            groups[ident].setdefault(company['company_id'],[]).append(row)
    result=[]
    for (_,metric,basis,unit), companies_by_id in groups.items():
        matched={cid:items[0] for cid,items in companies_by_id.items() if len(items)==1}
        if len(matched)>1:
            result.append({'product':next(iter(matched.values()))['product'],'metric':metric,'basis':basis,
                           'unit':unit,'values':matched})
    return result


PERFORMANCE_INDICATORS={
    'performance_ebitda_margin':('EBITDA Margin','%','손익에 반영된 감가·무형상각 포함 EBITDA / 매출'),
    'gpa':('GP/A (평균)','%','매출총이익 / 평균총자산'),
    'roe':('ROE','%','순이익 / 평균자기자본'),
    'roic_proxy':('ROIC (대용)','%','NOPAT / 평균(자본 + 이자부부채 − 전체 현금성자산)'),
    'ppe_turnover':('유형자산회전율','배','매출 / 평균유형자산'),
    'asset_turnover_perf':('총자산회전율','배','매출 / 평균총자산'),
    'capex_ocf':('CAPEX / OCF','배','현금 CAPEX / 양수 영업현금흐름'),
    'net_debt_ebitda_verified':('순차입금 / EBITDA','배','검증된 순차입금 / 양수 손익 기준 EBITDA'),
    'revenue_growth':('매출 성장률','%','동일 연간 공시 전년 대비 매출 성장률'),
}

def compare(analyses):
    companies=[]
    # No manufacturer vs bank performance ranking. The additional comparison
    # requires the selected same-scope calendar fiscal year and source inputs.
    profiles={a.get('financials',{}).get('statement_profile') for a in analyses}
    advanced_allowed=profiles=={'general'} or (len(profiles)==1 and None not in profiles and 'financial_institution' not in profiles)
    indicators=dict(INDICATORS)
    if advanced_allowed:
        indicators.update({k:dict(label=v[0],unit=v[1],definition=v[2]+' · 동일 기간, 선택 기업군(산업 평균 아님)') for k,v in PERFORMANCE_INDICATORS.items()})

    for a in analyses:
        drivers=driving_changes(a)
        ops=a['operations']
        business=a['business_metrics']
        series=[{**row,'metrics':dict(row['metrics'])} for row in a['benchmark_series']]
        perf=a.get('performance') or {}
        if advanced_allowed and perf.get('annual') and not perf.get('bank') and perf.get('scope')==a.get('scope'):
            indexed={r['year']:r for r in series}
            for metric in perf.get('series',[]):
                if metric['key'] not in PERFORMANCE_INDICATORS:continue
                for point in metric['points']:
                    year=point['year'];row=indexed.get(year)
                    if not row or not row.get('calendar_verified') or row.get('revision_pending') or point['value'] is None or not point.get('evidence_ids'):continue
                    if metric['key']=='revenue_growth':
                        prior=indexed.get(year-1)
                        if not prior or not prior.get('calendar_verified') or prior.get('revision_pending') or prior.get('discontinued')!=row.get('discontinued'):continue
                    if not all(e in a['evidence'] for e in point['evidence_ids']):continue
                    row['metrics'][metric['key']]={'value':point['value'],'evidence_ids':point['evidence_ids']}
        variance=[]
        if advanced_allowed and perf.get('annual') and perf.get('scope')==a.get('scope'):
            indexed={r['year']:r for r in series}
            for b in perf.get('variance_history',[]):
                if b['label'] not in ('영업이익률','매출원가율','판관비율','매출총이익률','EBITDA Margin'):continue
                y=b['year'];prev=indexed.get(y-1);cur=indexed.get(y)
                if not prev or not cur or not all(r.get('calendar_verified') and not r.get('revision_pending') for r in (prev,cur)) or prev.get('discontinued')!=cur.get('discontinued'):continue
                if not b.get('reconciles') or not b.get('evidence_ids') or not all(e in a['evidence'] for e in b['evidence_ids']):continue
                variance.append(b)
        ids=set()
        for b in variance:ids.update(b['evidence_ids'])
        for row in series:
            ids.update(ref for point in row['metrics'].values() for ref in point['evidence_ids'])
        for row in ops:
            ids.update(ref for point in row['production'] for ref in point['evidence_ids'])
        for row in business:
            ids.update(ref for point in row['projects'] for ref in point['evidence_ids'])
        for row in drivers.values():
            ids.update(row['evidence_ids'])
            for change in (row['increase'],row['decrease']):
                if change:
                    ids.update(change['evidence_ids'])
        companies.append({'company_id':a['company_id'],'name':a['company'],'series':series,'operations':ops,
                          'business':business,'drivers':drivers,'variance':variance,'evidence':{key:a['evidence'][key] for key in sorted(ids)}})
    years=[row['year'] for row in companies[0]['series']]
    coverage={}
    for key in indicators:
        checks=[]
        for i,year in enumerate(years):
            values=[company['series'][i]['metrics'][key]['value'] for company in companies
                    if key in company['series'][i]['metrics']]
            checks.append({'year':year,'available':len(values),'common':len(values)==len(companies),
                           'median':median(values) if len(values)>=2 else None})
        coverage[key]=checks
    return {'companies':companies,'years':years,'scope':analyses[0]['scope'],'as_of':analyses[0]['as_of'],
            'indicators':indicators,'coverage':coverage,'missing':MISSING,
            'matched_production':{year:comparable_operations(companies,year) for year in years}}
