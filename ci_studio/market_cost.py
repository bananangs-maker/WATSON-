"""Opt-in market data collection. Never adds API calls to company searches."""
import asyncio
import calendar
from datetime import date, timedelta
from statistics import mean
from . import external_data as ext, db, job_progress
from .performance import valid
from .dart import remember

def monthly_beta(points):
    """36 adjacent month-end price-return pairs, stock share count unchanged.
    Unadjusted prices exclude dividends; the estimate is not a total-return beta.
    Any share count change or missing month withholds the estimate.
    """
    if len(points)!=37:return None
    ordered=sorted(points,key=lambda r:r['month'])
    if len({r['month'] for r in ordered})!=37:return None
    if len({r.get('market') for r in ordered})!=1:return None
    if not all(valid(r.get('stock'),r.get('index'),r.get('shares')) and min(r['stock'],r['index'],r['shares'])>0 for r in ordered):return None
    if len({r['shares'] for r in ordered})!=1:return None
    x=[];y=[]
    for a,b in zip(ordered,ordered[1:]):
        ay,am=map(int,(a['month'][:4],a['month'][4:]));by,bm=map(int,(b['month'][:4],b['month'][4:]))
        if by*12+bm-ay*12-am!=1:return None
        x.append(b['index']/a['index']-1);y.append(b['stock']/a['stock']-1)
    mx,my=mean(x),mean(y)
    variance=sum((r-mx)**2 for r in x)
    if variance<1e-9:return None
    cov=sum((a-mx)*(b-my) for a,b in zip(x,y))
    beta=cov/variance
    return beta if valid(beta) else None

def month_ends(end):
    for i in range(37):
        n=end.year*12+end.month-1-i;y,m=divmod(n,12);m+=1
        yield date(y,m,calendar.monthrange(y,m)[1])

async def collect(ctx,company):
    end=date(ctx.year,12,31)
    if ctx.period!='annual' or ctx.quarter!=4 or end>min(ctx.as_of,date.today()):
        return {'collected':0,'errors':['완료된 연간 결산일만 지원합니다.']}
    key=f'v2-wacc-market:{ctx.company_id}:{end.isoformat()}'
    prior=await asyncio.to_thread(db.setting,key,{})
    if prior.get('beta') is not None and prior.get('rf') is not None:return {'collected':len(prior['points']),'errors':[]}
    result={'end':end.isoformat(),'points':[],'errors':[],'collected_at':date.today().isoformat()}
    code=company.get('stock_code')
    if not code:return {'collected':0,'errors':['비상장기업은 시장 베타 및 시가총액 자동 산출 대상이 아닙니다.']}
    import httpx
    async with httpx.AsyncClient(timeout=12,follow_redirects=False) as client:
        # A previous full month avoids using a not-yet-published current-month
        # average. Validate the actual series name and unit before using it.
        try:
            before=end.replace(day=1)-timedelta(days=1);period=before.strftime('%Y%m')
            rf=await ext.ecos_series('817Y002','010200000','M',period,period,client)
            name=''.join(str(rf.get('name','')).split())
            values=[r['value'] for r in rf['rows'] if r['period']==period and valid(r['value'])]
            if '국고채' in name and '3년' in name and '%' in str(rf.get('unit')) and len(values)==1:
                result['rf']=values[0];result['rf_source']={'period':period,'table':rf['table'],'item':rf['item'],'name':rf['name']}
            else:result['errors'].append('ECOS 국고채 3년 월 금리 명칭·단위 미확인')
        except (ext.SourceError,KeyError,TypeError,ValueError) as e:
            result['errors'].append('ECOS 금리 미확인' + (': '+str(e) if isinstance(e,ext.SourceError) else ''))
        # Cache compact matched observations; no requests from ordinary company search.
        existing={r['month']:r for r in prior.get('points',[])}
        market=None
        for target in month_ends(end):
            month=target.strftime('%Y%m')
            job_progress.step('market','시장 베타 월말 가격 대조 중',period=month)
            point=existing.get(month)
            if point and (market is None or point['market']==market):
                market=point['market'];result['points'].append(point);continue
            try:
                q=await ext.quote_at(code,target,market=market,client=client,preferred=market)
                if not q or q.get('market') not in ext.INDEX_MARKETS or not valid(q.get('close'),q.get('shares')):raise ext.SourceError('상장 종목 가격·주식수 미확인')
                market=q['market'];day=date.fromisoformat(q['date'])
                if day.strftime('%Y%m')!=month or day>target:raise ext.SourceError('동일 월말 거래일 미확인')
                raw=await ext.get('KRX',ext.INDEX_MARKETS[market],{'basDd':day.strftime('%Y%m%d')},ttl=86400,client=client)
                names={'KOSPI':{'코스피','KOSPI'},'KOSDAQ':{'코스닥','KOSDAQ'}}[market]
                rows=[r for r in raw['OutBlock_1'] if r.get('IDX_NM') in names and str(r.get('BAS_DD','')).replace('-','')==day.strftime('%Y%m%d')]
                if len(rows)!=1 or not valid(ext.numeric(rows[0].get('CLSPRC_IDX'))):raise ext.SourceError('공식 종합지수 동일 거래일 미확인')
                point={'month':month,'date':q['date'],'market':market,'stock':q['close'],'shares':q['shares'],'index':ext.numeric(rows[0]['CLSPRC_IDX']),'provider':q['provider'],'market_cap':q.get('market_cap')}
                result['points'].append(point)
                # Share change invalidates this price-only beta; stop early.
                if len({r['shares'] for r in result['points']})>1:
                    result['errors'].append('상장주식수 변동 · 수정주가 미확보로 가격 베타 보류');break
            except (ext.SourceError,KeyError,ValueError,TypeError) as e:
                result['errors'].append(month+' '+(str(e) if isinstance(e,ext.SourceError) else '자료 형식 미확인'));break
        result['beta']=monthly_beta(result['points'])
        if result['beta'] is not None:
            ordered=sorted(result['points'],key=lambda x:x['month'])
            result['market_price_cagr'] = ((ordered[-1]['index']/ordered[0]['index'])**(1/3)-1)*100
        if result['beta'] is None and not result['errors']:result['errors'].append('36개 연속 월 수익률 미확보 또는 시장 분산 부족')
        result['limitation']='36개월 월말 가격수익률 베타 대용치(배당 및 수정주가 미반영). 상장주식수 변동 시 미산출. 시장위험프리미엄은 미래 기대수익률 가정으로 직접 입력.'
        await asyncio.to_thread(remember,key,result)
    return {'collected':len(result['points'])+int(result.get('rf') is not None),'errors':result['errors']}
