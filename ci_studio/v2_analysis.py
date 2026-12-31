"""V2 financial dashboards; deterministic calculation and provenance (no model estimates)."""
import calendar, json, math
from datetime import date
from . import db, store, filing_analysis
from .finance import Financials, div, plus, minus, shift, LABELS, FORMULAS
from .models import timestamp
from .parsing import number

# Exact standard IDs; ambiguous extensions never silently inferred.
EXTRA = {
 'eps':('기본 주당순이익','eps','ifrs-full_BasicEarningsLossPerShare'),
 'gross_profit':('매출총이익','flow','ifrs-full_GrossProfit'),
 'pretax_profit':('법인세차감전순이익','flow','ifrs-full_ProfitLossBeforeTax'),
 'parent_income':('지배기업 소유주 귀속 순이익','flow','ifrs-full_ProfitLossAttributableToOwnersOfParent'),
 'finance_income':('금융수익','flow','ifrs-full_FinanceIncome'),
 'finance_cost':('금융비용','flow','ifrs-full_FinanceCosts'),
 'other_income':('기타수익','flow','dart_OtherGains'),
 'other_cost':('기타비용','flow','dart_OtherLosses'),
 'noncurrent_assets':('비유동자산','instant','ifrs-full_NoncurrentAssets'),
 'noncurrent_liabilities':('비유동부채','instant','ifrs-full_NoncurrentLiabilities'),
 'ppe':('유형자산','instant','ifrs-full_PropertyPlantAndEquipment'),
 'intangible':('무형자산','instant','ifrs-full_IntangibleAssetsOtherThanGoodwill'),
 'goodwill':('영업권','instant','ifrs-full_Goodwill'),
 'parent_equity':('지배기업 소유주 지분','instant','ifrs-full_EquityAttributableToOwnersOfParent'),
 'minority_equity':('비지배지분','instant','ifrs-full_NoncontrollingInterests'),
 'retained':('이익잉여금','instant','ifrs-full_RetainedEarnings'),
 'capital':('자본금','instant','ifrs-full_IssuedCapital'),
 'capital_surplus':('자본잉여금','instant','dart_CapitalSurplus'),
 'financial_assets_current':('유동금융자산','instant','ifrs-full_CurrentFinancialAssets'),
 'financial_assets_noncurrent':('비유동금융자산','instant','ifrs-full_NoncurrentFinancialAssets'),
 'financial_liabilities_current':('유동금융부채','instant','ifrs-full_CurrentFinancialLiabilities'),
 'financial_liabilities_noncurrent':('비유동금융부채','instant','ifrs-full_NoncurrentFinancialLiabilities'),
}
CALC = {
 'gross_margin':('매출총이익률','%','매출총이익 / 매출 × 100'),
 'sga_ratio':('판매관리비율','%','판매관리비 / 매출 × 100'),
 'cost_ratio':('총 영업비용률','%','(매출원가 + 판매관리비) / 매출 × 100'),
 'parent_roe':('지배주주 ROE','%','지배주주 순이익 / 평균 지배주주 자본 × 100'),
 'leverage':('재무 레버리지','배','평균 자산 / 평균 자본'),
 'dupont_margin':('듀퐁 순이익률','%','전체 순이익 / 매출 × 100'),
 'gp_assets':('GP/A','%','매출총이익 / 평균 자산 × 100'),
 'roic':('ROIC','%','NOPAT / 평균 투자자본 × 100 (투자자본=자본+이자부부채-현금; 공시 세율 확인 필요)'),
 'working_capital':('운전자본','원','유동자산 - 유동부채'),
 'operating_wc':('순영업운전자본','원','매출채권 + 재고 - 매입채무'),
 'financial_assets':('금융자산 합계','원','유동금융자산 + 비유동금융자산'),
 'financial_liabilities':('금융부채 합계','원','유동금융부채 + 비유동금융부채'),
 'net_financial_assets':('순금융자산','원','금융자산 - 금융부채'),
 'operating_cycle':('영업순환주기','일','DSO + DIO'),
 'ar_turnover':('매출채권회전율','배','365 / DSO'),
 'inventory_turnover':('재고자산회전율','배','365 / DIO'),
 'ap_turnover':('매입채무회전율','배','365 / DPO (매출원가 대용)'),
 'ccr':('현금전환비율(CCR)','배','영업현금흐름 / 순이익 (순이익 양수일 때)'),
 'ccr_signed':('영업현금흐름 / 순이익','배','영업현금흐름 / 순이익 (손실 시 부호 해석 주의)'),
 'per':('시가 기준 PER','배','해당 시점 시가총액 / 지배주주 TTM 순이익'),
 'pbr':('시가 기준 PBR','배','해당 시점 시가총액 / 지배주주 자본'),
 'psr':('PSR','배','시가총액 / TTM 매출'),
 'pcr':('PCR','배','시가총액 / TTM 영업현금흐름'),
 'ev':('기업가치(EV)','원','시가총액 + 이자부부채 - 사용가능현금'),
 'ev_ebitda':('EV/EBITDA','배','EV / TTM EBITDA'),
 'price_return':('종가 변동률 (미수정)','%','해당 시점 종가 / 전년 동기 종가 - 1 (배당·분할 미조정)'),
}
MONEY={k:v[0] for k,v in EXTRA.items()}
METADATA={**{k:{'label':v,'unit':'원','formula':FORMULAS.get(k,'공시 계정')} for k,v in LABELS.items()},
          **{k:{'label':v,'unit':'원','formula':'OpenDART 표준계정 '+EXTRA[k][2]} for k,v in MONEY.items()},
          **{k:{'label':v[0],'unit':v[1],'formula':v[2]} for k,v in CALC.items()}}
from .finance import PERCENT,RATIOS,DAYS
METADATA['eps']['unit']='원/주'
METADATA['eps_growth']={'label':'EPS 성장률','unit':'%','formula':'공시 기본주당순이익의 전년 동기 대비 증감 / 전년 동기 절댓값 × 100. TTM은 가중평균주식수 검증 없이는 산출하지 않음.'}
for k in PERCENT:METADATA[k]['unit']='%'
for k in RATIOS:METADATA[k]['unit']='배'
for k in DAYS:METADATA[k]['unit']='일'
for k in ('market_cap','close','open','high','low','volume','turnover','shares','daily_change'):
    METADATA[k]={'label':{'market_cap':'시가총액','close':'종가','open':'시가','high':'고가','low':'저가','volume':'거래량','turnover':'거래대금','shares':'상장주식수','daily_change':'등락률'}[k],
                 'unit':'주' if k in ('shares','volume') else '%' if k=='daily_change' else '원/주' if k in ('close','open','high','low') else '원','formula':'금융위원회 주식시세정보 또는 KRX 공식 일별매매정보'}

GROWTH=['revenue','gross_profit','operating_profit','net_income','cogs','sga','assets','liabilities','equity','parent_equity']
for k in GROWTH:METADATA[k+'_growth']={'label':METADATA[k]['label']+' 성장률','unit':'%','formula':'(당기-전년 동기)/|전년 동기| × 100; 적자/흑자전환 별도 표시'}

def finite(x):
    v=number(x)
    return v if v is not None and math.isfinite(v) else None

def period_end(year,q):
    return date(year,q*3,calendar.monthrange(year,q*3)[1])

def extra_facts(cid,as_of,scope,demo):
    if demo:return {}
    with db.connection() as c:
        rows=db.rows(c,"""SELECT id, content, reference_date, published_at, external_id FROM documents
           WHERE company_id=? AND provider='OpenDART' AND scope=? AND published_at<=? ORDER BY published_at,id""",(cid,scope,timestamp(as_of)))
    exact={v[2]:k for k,v in EXTRA.items()}
    out={}
    for doc in rows:
        try:items=json.loads(doc['content']).get('list',[])
        except (ValueError,AttributeError):continue
        d=date.fromisoformat(doc['reference_date']);q=(d.month+2)//3;y=d.year
        candidates={}
        for i,row in enumerate(items):
            k=exact.get(row.get('account_id'));kind=row.get('sj_div')
            if not k or row.get('currency','KRW')!='KRW':continue
            if EXTRA[k][1]=='instant':
                if kind!='BS':continue
                fields=[('instant','thstrm_amount')]
            else:
                if kind not in ('IS','CIS'):continue
                fields=[('ytd','thstrm_amount')] if q==4 else [('ytd','thstrm_add_amount'),('quarter','thstrm_amount')]
            for basis,field in fields:
                val=finite(row.get(field))
                if val is not None:candidates.setdefault((k,y,q,basis),[]).append((val,doc['id'],i,field))
        for key,values in candidates.items():
            if len({v[0] for v in values})==1:out[key]=values[0]
            else:out.pop(key,None)
    return out

def get_extra(index,k,y,q,period):
    def exact(a,b,kind):return index.get((k,a,b,kind),(None,))[0]
    if EXTRA[k][1]=='instant':return exact(y,q,'instant')
    if k=='eps':
        if period=='quarter':return exact(y,q,'quarter') if q!=4 else None
        if period in ('annual','ytd') or period=='ttm' and q==4:return exact(y,q,'ytd')
        return None
    if period=='annual':return exact(y,4,'ytd') if q==4 else None
    if period=='ytd':return exact(y,q,'ytd')
    if period=='quarter':
        value=exact(y,q,'quarter')
        if value is not None:return value
        return exact(y,q,'ytd') if q==1 else minus(exact(y,q,'ytd'),exact(y,q-1,'ytd'))
    return exact(y,4,'ytd') if q==4 else minus(plus(exact(y,q,'ytd'),exact(y-1,4,'ytd')),exact(y-1,q,'ytd'))

def build(cid,as_of,year,quarter,period,scope,demo,start_year):
    if not 2015<=start_year<=year<=2100 or year-start_year>9:raise ValueError('분석 범위는 1~10개년입니다.')
    c=store.company(cid)
    if bool(c['demo'])!=demo:raise ValueError('실제/가상 데이터 영역 불일치')
    cutoff=date.fromisoformat(as_of)
    fin=store.financials(cid,as_of,scope,True,demo,strict=not demo)
    extra=extra_facts(cid,as_of,scope,demo)
    fiscal_ends={}
    if not demo:
        for doc in store.documents(cid,as_of,True,demo):
            if doc['scope']==scope and doc['provider']=='DART 감사보고서':
                end=date.fromisoformat(doc['reference_date'])
                fiscal_ends[end.year]=end
        for end in list(fiscal_ends.values()):
            # The audit parser verifies both current and comparative closing dates.
            prior=end.year-1
            fiscal_ends.setdefault(prior,date(prior,end.month,calendar.monthrange(prior,end.month)[1]))
    non_calendar=any(d.month!=12 for d in fiscal_ends.values())
    periods=[(y,4) for y in range(start_year,year+1)] if period=='annual' else [(y,q) for y in range(start_year,year+1) for q in range(1,5) if (y,q)<=(year,quarter)]
    def raw(y,q,mode):
        r=fin.report(y,q,mode)
        v=dict(r['values'])
        v.update({k:get_extra(extra,k,y,q,mode) for k in EXTRA})
        if v['gross_profit'] is None:v['gross_profit']=minus(v['revenue'],v['cogs'])
        if v['noncurrent_assets'] is None:v['noncurrent_assets']=minus(v['assets'],v['current_assets'])
        if v['noncurrent_liabilities'] is None:v['noncurrent_liabilities']=minus(v['liabilities'],v['current_liabilities'])
        if scope=='OFS':v['parent_equity']=v['equity'];v['parent_income']=v['net_income']
        return r,v
    rows=[]
    for y,q in periods:
        end=fiscal_ends.get(y,period_end(y,q)) if period=='annual' else period_end(y,q)
        r,v=raw(y,q,period)
        _,prev=raw(y-1,q,period)
        def average(k):return div(plus(v.get(k),prev.get(k)),2)
        v['gross_margin']=div(v['gross_profit'],v['revenue'],100)
        v['sga_ratio']=div(v['sga'],v['revenue'],100)
        v['cost_ratio']=div(plus(v['cogs'],v['sga']),v['revenue'],100)
        v['dupont_margin']=div(v['net_income'],v['revenue'],100)
        for k in ('parent_roe','leverage','gp_assets','roic'):v[k]=None
        if period in ('annual','ttm'):
            v['parent_roe']=div(v['parent_income'],average('parent_equity'),100)
            v['leverage']=div(average('assets'),average('equity'))
            v['gp_assets']=div(v['gross_profit'],average('assets'),100)
            tax_rate=div(v['tax'],v['pretax_profit'])
            invested=minus(plus(average('equity'),average('debt')),average('available_cash'))
            if tax_rate is not None and 0<=tax_rate<=1 and v['operating_profit'] is not None:
                v['roic']=div(v['operating_profit']*(1-tax_rate),invested,100)
        v['working_capital']=minus(v['current_assets'],v['current_liabilities'])
        v['operating_wc']=minus(plus(v['receivables'],v['inventory']),v['payables'])
        v['financial_assets']=plus(v['financial_assets_current'],v['financial_assets_noncurrent'])
        v['financial_liabilities']=plus(v['financial_liabilities_current'],v['financial_liabilities_noncurrent'])
        v['net_financial_assets']=minus(v['financial_assets'],v['financial_liabilities'])
        v['operating_cycle']=plus(v['dso'],v['dio'])
        v.update({k:div(365,v[d]) for k,d in [('ar_turnover','dso'),('inventory_turnover','dio'),('ap_turnover','dpo')]})
        v['ccr']=div(v['cfo'],v['net_income'])
        v['ccr_signed']=v['cfo']/v['net_income'] if v['cfo'] is not None and v['net_income'] not in (None,0) else None
        v['eps_growth']=div(minus(v['eps'],prev['eps']),abs(prev['eps']) if prev['eps'] is not None else None,100)
        transitions={}
        for k in GROWTH:
            p,c=prev.get(k),v.get(k)
            v[k+'_growth']=div(minus(c,p),abs(p) if p is not None else None,100)
            if c is not None and p is not None:
                if p<0<=c:transitions[k]='흑자/양수 전환'
                elif p>=0>c:transitions[k]='적자/음수 전환'
        if r.get('statement_profile')=='financial_institution':
            for k in ('gross_margin','sga_ratio','cost_ratio','dupont_margin','asset_turnover','gp_assets','roic','working_capital','operating_wc','operating_cycle','ar_turnover','inventory_turnover','ap_turnover','ccr','ccr_signed'):
                v[k]=None
        if end>cutoff or (non_calendar and period!='annual'):v={k:None for k in v};transitions={}
        er={k:sorted({a[1] for (m,yy,qq,b),a in extra.items() if m==k and yy in (y,y-1)}) for k in EXTRA}
        sources=sorted(set(r['source_ids'])|{x for ids in er.values() for x in ids})
        # Financials from public information only; market price as of report period end.
        tv=v if period in ('annual','ttm') else raw(y,q,'ttm')[1]
        valuation={k:tv.get(k) if end<=cutoff and not(non_calendar and period!='annual') else None for k in ('parent_income','revenue','cfo','ebitda')}
        rows.append({'year':y,'quarter':q,'label':(f'{y}.{end.month:02d}' if end.month!=12 else str(y)) if period=='annual' else f'{y}.{q*3:02d}','valuation_inputs':valuation,
                     'date':end.isoformat(),'values':v,'source_ids':sources,'transitions':transitions,
                     'statement_profile':r.get('statement_profile','general'),'ebitda_basis':r.get('ebitda_basis'),
                     'market':None,'period_status':'비12월 결산 · 연간 조회 필요' if non_calendar and period!='annual' else '기준일 이후' if end>cutoff else '확인' if any(x is not None for x in v.values()) else '미수집'})
    return {'rows':rows,'metrics':METADATA,'period':period,'scope':scope,'as_of':as_of,
            'year':year,'quarter':quarter,'start_year':start_year,'demo':demo,'non_calendar_fiscal_year':non_calendar,
            'statement_profile':'financial_institution' if any(row['statement_profile']=='financial_institution' for row in rows) else 'general'}

def merge_market(data,quotes):
    old={}
    for row in data['rows']:
        q=quotes.get(row['date']);v=row['values']
        if not q:continue
        row['market']=q;v.update({k:q.get(k) for k in ('market_cap','close','open','high','low','volume','turnover','shares','daily_change')})
        cap=v['market_cap']
        v['pbr']=div(cap,v.get('parent_equity'))
        trailing=row.get('valuation_inputs',v if data['period'] in ('annual','ttm') else {})
        v['per']=div(cap,trailing.get('parent_income'));v['psr']=div(cap,trailing.get('revenue'));v['pcr']=div(cap,trailing.get('cfo'))
        v['ev']=plus(cap,v.get('net_debt'));v['ev_ebitda']=div(v['ev'],trailing.get('ebitda'))
        denominators={'per':trailing.get('parent_income'),'pbr':v.get('parent_equity'),
                      'psr':trailing.get('revenue'),'pcr':trailing.get('cfo'),'ev_ebitda':trailing.get('ebitda')}
        row['valuation_unavailable']={k:('분모 미확인' if x is None else '분모 0 이하' if x<=0 else '계산 자료 미확인')
                                      for k,x in denominators.items() if v.get(k) is None}
        previous=old.get((row['year']-1,row['quarter']))
        v['price_return']=div(minus(v['close'],previous),previous,100)
        old[row['year'],row['quarter']]=v['close']
    return data
