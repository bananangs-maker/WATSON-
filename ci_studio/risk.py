"""Explainable experimental rule model, never a probability of default."""
import hashlib
import json
from .finance import div, minus, shift
from . import credit_events
from .filing_risk import rules as disclosure_rules

VERSION='rules-0.5'
DEFAULT = {'weights':{'liquidity':25,'cashflow':25,'debt':20,'working_capital':10,'investment':10,'accounting':10},
 'thresholds':{'cash_coverage':0.5,'current_ratio':100,'interest_coverage':1,'net_debt_ebitda':5,
               'receivables_gap':20,'inventory_gap':20,'minimum_coverage':0.6,
               'overdue_ratio_pp':1,'valuation_ratio_pp':1,'maturity_share':0.5}}
GROUPS={'liquidity':'유동성','cashflow':'현금흐름','debt':'채무상환','working_capital':'운전자본','investment':'투자·조달','accounting':'회계·감사'}
GRADE_ORDER={'정상':0,'관심':1,'주의':2,'경계':3,'심각':4,'평가 유보':-1}


def config_with_defaults(config=None):
    config = config or DEFAULT
    return {'weights': DEFAULT['weights'] | config['weights'],
            'thresholds': DEFAULT['thresholds'] | config['thresholds']}


def validate_config(payload):
    if not isinstance(payload,dict) or not isinstance(payload.get('weights'),dict) or not isinstance(payload.get('thresholds'),dict):
        raise ValueError('위험 설정의 항목을 확인하십시오.')
    if set(payload.get('weights',{}))!=set(DEFAULT['weights']):raise ValueError('가중치 영역 불일치')
    required=set(DEFAULT['thresholds'])-{'overdue_ratio_pp','valuation_ratio_pp','maturity_share'}
    submitted=set(payload.get('thresholds',{}))
    if not required<=submitted<=set(DEFAULT['thresholds']):raise ValueError('임계값 항목 불일치')
    payload=config_with_defaults(payload)
    if any(type(v) not in (int,float) or not 0<=v<=100 for v in payload['weights'].values()) or sum(payload['weights'].values())!=100:raise ValueError('가중치는 0~100, 합계 100 필요')
    if any(type(v) not in (int,float) or not 0<v<=1000 for v in payload['thresholds'].values()):raise ValueError('임계값 범위 확인')
    if any(payload['thresholds'][key]>1 for key in ('minimum_coverage','maturity_share')):raise ValueError('확보율과 만기 집중 임계값은 0~1')
    if any(payload['thresholds'][key]>100 for key in ('overdue_ratio_pp','valuation_ratio_pp')):raise ValueError('비중 변화 임계값은 0~100%p')
    return payload


def current_ratio_risk(fin, values, year, quarter, threshold):
    ratio=values['current_ratio']
    warning,caution,severe=(round(threshold*fraction,8) for fraction in (.9,.7,.5))
    criterion=(f'유동비율 {severe:g}% 미만 심각, {severe:g}~{caution:g}% 미만 경계, '
               f'{caution:g}~{warning:g}% 미만 주의, {warning:g}~{threshold:g}% 미만 관심')
    if ratio is None or values['current_assets']<0:
        return None,0,criterion
    prior_assets=fin.value('current_assets',year-1,quarter,'ttm')
    prior_liabilities=fin.value('current_liabilities',year-1,quarter,'ttm')
    prior_ratio=div(prior_assets,prior_liabilities,100) if prior_assets is not None and prior_assets>=0 else None
    for cutoff,level,severity in ((severe,'심각',90),(caution,'경계',70),(warning,'주의',50),
                                  (threshold,'관심',35),(float('inf'),'기준 충족',0)):
        if ratio<cutoff:
            break
    return {'ratio':ratio,'level':level,'assets':values['current_assets'],'liabilities':values['current_liabilities'],
            'shortfall':max(0,values['current_liabilities']-values['current_assets']),
            'change_pp':minus(ratio,prior_ratio),'prior_ratio':prior_ratio},severity,criterion


def evaluate(fin,year,quarter,records,config=None,*,analysis=None):
    config=config_with_defaults(config)
    t=config['thresholds']
    r=fin.report(year,quarter,'ttm')
    v=r['values']; rules=[]
    banking=r.get('statement_profile')=='financial_institution'
    def rule(code,group,title,known,trigger,severity,observed,criterion,sources=None):
        if banking and code not in ('A01','E01','E02'):
            known=False;trigger=False;observed=None
            criterion='금융업에 일반기업 위험 산식 적용 유보'
        rules.append({'code':code,'group':group,'title':title,'evaluable':bool(known),
         'triggered':bool(known and trigger),'severity':severity if known and trigger else 0,
         'observed':observed,'criterion':criterion,'source_ids':sources or r['source_ids']})
    cc=v['cash_coverage']; cr=v['current_ratio']
    rule('L01','liquidity','12개월 만기 대비 현금 부족',cc is not None,cc is not None and cc<t['cash_coverage'],80,cc,f"현금/12개월 만기 < {t['cash_coverage']}")
    liquidity,severity,criterion=current_ratio_risk(fin,v,year,quarter,t['current_ratio'])
    rule('L02','liquidity','유동비율 기준 미달',liquidity is not None,severity>0,severity,liquidity,criterion)
    if liquidity is not None:
        rules[-1]['level']=liquidity['level']
        years=(year,year-1) if liquidity['prior_ratio'] is not None else (year,)
        rules[-1]['source_ids']=sorted({f['document_id'] for y in years for metric in ('current_assets','current_liabilities')
            if (f:=fin.index.get((metric,y,quarter,'instant')))})
    quarters=[fin.report(*shift(year,quarter,-i),'quarter') for i in range(4)]
    cfos=[x['values']['cfo'] for x in quarters]
    known=all(x is not None for x in cfos)
    rule('C01','cashflow','4분기 연속 영업현금흐름 적자',known,known and all(x<0 for x in cfos),85,cfos,'개별 분기 CFO < 0, 연속 4회',sorted(set(s for x in quarters for s in x['source_ids'])))
    rule('C02','cashflow','이익과 현금흐름 괴리',v['operating_profit'] is not None and v['cfo'] is not None,
         v['operating_profit'] is not None and v['cfo'] is not None and v['operating_profit']>0 and v['cfo']<0,65,{'영업이익':v['operating_profit'],'CFO':v['cfo']},'TTM 영업이익 > 0 & TTM CFO < 0')
    cash_loss=v
    period='최근 12개월'
    cash_sources=r['source_ids']
    if quarter<4 and (v['cfo'] is None or v['operating_profit'] is None):
        ytd=fin.report(year,quarter,'ytd')
        cash_loss=ytd['values']
        cash_sources=ytd['source_ids']
        period=f'{quarter}분기 누적'
    cfo,operating=cash_loss['cfo'],cash_loss['operating_profit']
    cash_loss_known=cr is not None and cfo is not None and operating is not None
    rule('C03','cashflow','영업손실·현금 유출과 유동성 부족 동시 발생',cash_loss_known,
         cash_loss_known and cr<t['current_ratio'] and cfo<0 and operating<0,90,
         {'유동비율':cr,'기간':period,'영업현금흐름':cfo,'영업이익':operating},
         f"유동비율 < {t['current_ratio']}%, 같은 공시 기간 영업현금흐름·영업이익 모두 적자",cash_sources)
    ic=v['interest_coverage']; nd=v['net_debt_ebitda']
    rule('D01','debt','영업이익의 이자비용 미충당',ic is not None,ic is not None and ic<t['interest_coverage'],75,ic,f"이자보상배율 < {t['interest_coverage']}")
    rule('D02','debt','현금창출력 대비 순차입 과다',nd is not None,nd is not None and nd>t['net_debt_ebitda'],60,nd,f"순차입금/TTM EBITDA > {t['net_debt_ebitda']}; EBITDA≤0 별도 검토")
    ebitda=v['ebitda']; net=v['net_debt']
    rule('D03','debt','EBITDA 적자와 순차입 동시 발생',ebitda is not None and net is not None,ebitda is not None and net is not None and ebitda<=0 and net>0,85,{'EBITDA':ebitda,'순차입':net},'TTM EBITDA ≤ 0 & 순차입금 > 0')
    revenue_growth=fin.growth('revenue',year,quarter,'ttm')
    for code,metric,key in [('W01','receivables','receivables_gap'),('W02','inventory','inventory_gap')]:
        growth=fin.growth(metric,year,quarter,'ttm')
        gap=minus(growth,revenue_growth)
        rule(code,'working_capital','매출 대비 '+('채권' if metric=='receivables' else '재고')+' 증가 과다',gap is not None,gap is not None and gap>t[key],55,gap,f'전년동기 증가율 격차 > {t[key]}%p')
    fcf=v['fcf']; cff=v['cff']
    rule('I01','investment','FCF 적자와 외부조달 동시 확대',fcf is not None and cff is not None,fcf is not None and cff is not None and fcf<0 and cff>0,65,{'FCF':fcf,'재무CF':cff},'TTM FCF < 0 & 재무CF > 0')
    audits=[x for x in records if x['category']=='audit' and x['state']=='확인' and x['source_type'] not in ('언론 보도','사용자 입력')]
    audit=audits[-1]['payload'] if audits else None
    rule('A01','accounting','계속기업 불확실성 또는 비적정 의견',audit is not None, bool(audit and (audit.get('going_concern') or audit.get('opinion') not in ('적정',None))),90,audit,'공식 감사 검토에서 계속기업 불확실성 또는 비적정 의견', [audits[-1]['document_id']] if audits else [])
    for note in records:
        if note.get('category')=='note_signal' and note.get('state')=='확인' and note.get('source_type') in ('기업 공시','공공기관 공식 데이터'):
            p=note['payload']
            if p['group'] in GROUPS:
                rule(p['code'],p['group'],p['title'],True,True,p['severity'],p['observed'],p['criterion'],[note['document_id']])
                rules[-1]['origin']='note'
    financial_rules = rules[:]
    annual_notes = disclosure_rules(analysis,t) if not banking and analysis and 'risk_observations' in analysis else []
    rules.extend(row|{'origin':'note'} for row in annual_notes)
    area={}
    for group in GROUPS:
        available=[x for x in rules if x['group']==group and x['evaluable']]
        area[group]={'label':GROUPS[group],'score':max((x['severity'] for x in available),default=None),
                     'coverage':sum(x['evaluable'] for x in financial_rules if x['group']==group) /
                                sum(x['group']==group for x in financial_rules)}
    weights=config['weights']; total=sum(weights.values())
    coverage=sum(weights[k]*area[k]['coverage'] for k in weights)/total
    score=None; grade='평가 유보'
    if not banking and coverage>=t['minimum_coverage']:
        # Missing areas remain uncertainty; renormalize only observed areas and expose coverage.
        observed=sum(weights[k] for k in weights if area[k]['score'] is not None)
        score=round(sum(weights[k]*(area[k]['score'] or 0) for k in weights)/observed,1)
        grade=next(g for cutoff,g in [(20,'정상'),(35,'관심'),(50,'주의'),(70,'경계'),(101,'심각')] if score<cutoff)
        if (any(x['triggered'] and x['group']=='liquidity' for x in rules)
            and any(x['triggered'] and x['group']=='cashflow' for x in rules)):
            grade=max([grade,'경계'],key=GRADE_ORDER.get)
    credit=credit_events.confirmed(records)
    events=[entry for entry in credit if entry['payload']['event_type'] in credit_events.OUTCOME_TYPES]
    timeline=[entry['payload']|{'document_id':entry.get('document_id'),
               'published_on':entry['payload'].get('published_on') or entry.get('published_at','')[:10],
               'debt_rows':credit_events.debt_rows(entry['payload'])} for entry in reversed(credit)]
    # A confirmed filing about a distressed obligation has its own evidence and
    # remains visible even when incomplete accounts defer the aggregate grade.
    credit_alerts={}
    for entry in credit:
        p=entry['payload']
        if p['event_type'] not in ('covenant_breach','acceleration'):
            continue
        code='E01' if p['event_type']=='covenant_breach' else 'E02'
        credit_alerts[code]=(code,p,entry['document_id'])
    for code,p,document_id in credit_alerts.values():
        rule(code,'debt',p['title'],True,True,95,p.get('evidence') or p.get('occurred_at'),
             '회사의 공식 사건 공시', [document_id])
        rules[-1]['origin']='credit'
    signals=[x for x in rules if x['triggered']]
    urgent=[s['code'] for s in signals if s['code'] in ('N07','C03','A01','E01','E02')
            or (s['code']=='L02' and s['level']=='심각')]
    event_state=(events[-1]['payload']|{'document_id':events[-1].get('document_id'),
                 'debt_rows':credit_events.debt_rows(events[-1]['payload'])}) if events else None
    if event_state:
        headline={'label':{'default':'채무불이행 공시 확인','rehabilitation':'회생절차 신청 공시 확인','bankruptcy':'파산 신청 공시 확인'}[event_state['event_type']],
                  'kind':'event','document_id':event_state.get('document_id')}
    elif urgent:
        headline={'label':'긴급 검토 필요','kind':'urgent','document_id':None}
    else:
        headline={'label':'재무 위험등급 산출 보류' if grade=='평가 유보' else grade,
                  'kind':'grade','document_id':None}
    result={'version':VERSION,'grade':grade,'score':score,'coverage':round(coverage*100,1),
      'areas':area,'rules':rules,'signals':signals,'urgent_codes':urgent,
      'credit_timeline':timeline,'event_state':event_state,'headline':headline,
      'liquidity':liquidity,'config':config,'note_coverage':{'evaluated':sum(r['evaluable'] for r in annual_notes),'total':len(annual_notes)},'context':{'year':year,'quarter':quarter,'scope':fin.facts[0]['scope'] if fin.facts else None},
      'statement_profile':r.get('statement_profile','general'),'ebitda_basis':r.get('ebitda_basis'),
      'limitations':(['금융업 공시 구조 확인: 일반기업 재무 위험등급 산출 유보. 규제 자본·유동성·건전성 지표 별도 검증 필요.'] if banking else [])+['실증 검증 전 초기 규칙 모델', '위험점수는 부도확률이 아닙니다.',
        '미확인·추정·사용자 입력·뉴스 자료는 확정 재무위험 산식에서 제외됩니다.',
        '표본 기반 오경보율·탐지율·업종 임계값 검증은 아직 수행하지 않았습니다.']}
    result['fingerprint']=hashlib.sha256(json.dumps({'values':v,'evidence':r['source_ids'],'rules':rules,'events':credit,'config':config,'year':year,'quarter':quarter},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return result


def stress(v,maturities,assumptions):
    """User scenarios only. Never distribute undisclosed debt across months."""
    required=['available_cash','revenue','cfo','capex','interest','receivables','inventory']
    missing=[k for k in required if v.get(k) is None]
    if missing:
        return {'status':'insufficient','missing':missing,'points':[], 'method':'TTM 기반 사용자 가정 시뮬레이션'}
    cash=v['available_cash']; a=assumptions
    annual_delta=-(v['revenue']*a['sales_decline']*a['contribution_margin'])
    annual_delta-=v['revenue']*a['margin_decline']
    annual_delta-=v['revenue']*a['raw_material_share']*a['raw_material_rise']
    extra_wc=v['revenue']/365*a['extra_dso']+v['inventory']*a['inventory_rise']
    annual_interest=v['interest']+a['floating_debt']*a['rate_rise']
    # CFO already includes historical operating interest; subtract only incremental interest.
    annual_cash=v['cfo']+annual_delta-v['capex']*a['capex_multiplier']-(annual_interest-v['interest'])
    points=[]
    for months in [3,6,12]:
        # Only explicitly cumulative disclosed buckets. No 12-month-only allocation to 3/6.
        bucket=next((x for x in maturities if x.get('months')==months and x.get('cumulative') is True),None)
        if bucket is None:
            points.append({'months':months,'balance':None,'reason':'해당 누적 만기 구간의 공시값 미확인'}); continue
        due=bucket['principal']; cb=a['cb_put'] if months>=a['cb_put_month'] else 0
        if bucket.get('includes_cb_put'):
            cb=0
        funds=cash+annual_cash*months/12-extra_wc-due*(1-a['refinance_ratio'])-cb
        funds+=a['confirmed_credit']+a['additional_funding']
        points.append({'months':months,'balance':funds,'principal':due,'assumption':'연간 현금흐름 균등 발생 및 운전자본 충격 선반영 가정'})
    return {'status':'estimated','points':points,'assumptions':a,
       'formula':'사용가능현금 + 조정 연간 CFO×기간 - 조정 CAPEX×기간 - 추가이자×기간 - 운전자본충격 - 만기원금×(1-차환율) - 추가 CB풋 + 확정한도 + 가정조달',
       'caveats':['추정 자금 과부족이며 기업 생존기간이 아닙니다.','확정한도·추가조달은 사용자 가정입니다. 원문 확인 필요.','공시되지 않은 3·6개월 만기를 임의로 배분하지 않습니다.','CB 풋이 만기원금에 포함되면 중복 반영하지 않습니다.']}


def backtest(samples):
    """One independent evaluation per entity/cutoff. Reject post-event cutoffs."""
    seen=set(); details=[]
    grade_rows=[]; note_rows=[]
    from datetime import date
    for s in samples:
        identity=(s['company_id'],s['as_of'])
        if identity in seen:
            raise ValueError('동일 기업·기준일 중복 표본')
        seen.add(identity)
        cutoff=date.fromisoformat(s['as_of']); event=date.fromisoformat(s['event_date']) if s.get('event_date') else None
        if event and cutoff>=event:
            raise ValueError('사건 발생 이전 기준일만 허용')
        observed=date.fromisoformat(s['followup_until'])
        if observed<cutoff:
            raise ValueError('추적종료일이 분석일보다 빠릅니다.')
        # Fixed 365-day outcome horizon to prevent all negatives becoming false alarms.
        complete=(observed-cutoff).days>=365
        positive=event is not None and 0<(event-cutoff).days<=365 and event<=observed
        if not positive and not complete:
            details.append({**s,'excluded':'365일 추적 미완료'}); continue
        deferred=s['grade']=='평가 유보'
        grade_alert=GRADE_ORDER.get(s['grade'],-1)>=GRADE_ORDER['경계']
        note_alert=bool(s.get('note_signal_codes'))
        have_notes=note_alert or bool(s.get('note_evaluated'))
        lead=(event-cutoff).days if positive else None
        if not deferred:
            grade_rows.append((positive,grade_alert,lead))
        if have_notes:
            note_rows.append((positive,note_alert,lead))
        detail={**s,'positive_365d':positive,'alert':grade_alert,'note_alert':note_alert if have_notes else None}
        if deferred:detail['excluded']='평가 유보'
        details.append(detail)

    def counts(rows):
        tp=sum(positive and alert for positive,alert,_ in rows)
        fp=sum(not positive and alert for positive,alert,_ in rows)
        tn=sum(not positive and not alert for positive,alert,_ in rows)
        fn=sum(positive and not alert for positive,alert,_ in rows)
        return {'tp':tp,'fp':fp,'tn':tn,'fn':fn,'recall':div(tp,tp+fn),'false_positive_rate':div(fp,fp+tn),
                'lead_days':[lead for positive,alert,lead in rows if positive and alert],
                'eligible':len(rows)}
    grades=counts(grade_rows)
    return grades|{'aggregate_grade':grades,'note_alerts':counts(note_rows),'details':details,'horizon_days':365,
        'note':'입력한 표본에서 기준일 이후 365일을 평가합니다. 주석 평가는 개별 주석 규칙을 검증할 근거가 있는 시점만 집계합니다.'}

