"""Whole-document screening and reviewed, comparable note datasets.
Extracted candidates never silently become verified financial facts.
"""
import json,math,re
from .finance import div,minus

TOPICS={
 'geography':('지역별 매출',['지역','국가','외부고객 소재지','지리적']),
 'segment':('사업부문·제품',['부문','제품별','품목별']),
 'customer':('고객 집중도',['주요고객','주요 고객','고객에 대한 정보']),
 'cost':('비용구조',['성격별','원재료','종업원급여','감가상각']),
 'inventory':('재고자산',['재고자산','평가손실','평가충당']),
 'receivable':('매출채권·연체',['매출채권','연체','대손충당']),
 'ppe':('유형자산·투자',['유형자산','건설중인','설비투자']),
 'intangible':('무형자산·개발비',['무형자산','개발비','연구개발']),
 'debt':('차입·금리·만기',['차입금','이자율','만기','금융부채','사채']),
 'fx':('외화·민감도',['외화','환율','민감도','금리위험']),
 'related':('특수관계자·자금지원',['특수관계자','대여금','자금지원']),
 'guarantee':('담보·보증·약정',['담보','지급보증','우발','약정']),
 'going_concern':('계속기업',['계속기업','중요한 불확실성']),
 'subsequent':('보고기간 후 사건',['보고기간 후','보고기간후','후속사건']),
}
UNITS={'원':1,'천원':1000,'백만원':1_000_000,'억원':100_000_000}


def classify(text):
    return [k for k,(label,words) in TOPICS.items() if any(w in text for w in words)]


def scan(notes):
    findings=[]
    for n in notes:
        combined=n['title']+' '+n['body']+' '+n.get('tables_json','')
        topics=classify(combined)
        if not topics:continue
        tables=json.loads(n['tables_json']) if isinstance(n.get('tables_json'),str) else n.get('tables',[])
        risk_words=[w for w in ('계속기업','기한이익','연체','원리금 미지급','약정 위반','손상차손','지급보증') if w in combined]
        findings.append({'note_id':n['id'],'document_id':n['document_id'],'title':n['title'],
         'topics':topics,'topic_labels':[TOPICS[t][0] for t in topics],
         'table_count':len(tables),'locator':n['locator'],'risk_keywords':risk_words,
         'priority':min(100,20+15*len(risk_words)+5*len(topics)),
         'status':'원문 검토 필요', 'excerpt':n['body'][:600],
         'warning':'키워드 탐색 결과입니다. 부정문·해당없음·상환 완료 여부를 원문에서 확인해야 합니다.'})
    return sorted(findings,key=lambda x:(-x['priority'],x['note_id']))


def propose(note):
    """Retain raw cells; propose dates/units only when explicitly visible."""
    context=note['title']+' '+note['body']
    tables=json.loads(note['tables_json'])
    proposals=[]
    for i,t in enumerate(tables):
        grid=t['rows'];text=context+' '+json.dumps(grid,ensure_ascii=False)
        unit_matches=re.findall(r'단위\s*[:：]\s*(백만원|천원|억원|원)',text)
        units=set(unit_matches)
        unit=next(iter(units)) if len(units)==1 else None
        headers=grid[:3]
        periods=sorted(set(re.findall(r'(?<!\d)(20\d{2})(?!\d)',json.dumps(headers,ensure_ascii=False))))
        # No assumptions about "당기"/"전기" without a verified year mapping.
        proposals.append({'table_index':i,'raw_rows':grid,'locator':t['locator'],'unit_candidate':unit,
            'period_candidates':periods,'topics':classify(text),
            'confidence':'검토 필요','merged_cells':t.get('merged_cells',False),
            'required_review':['금액/비율 단위','각 열의 연도/분기','총계 행과 세부행 중복','집계 기준과 연결·별도','정정 및 분류 변경']})
    return proposals


def validate_dataset(data):
    required=('title','topic','unit','scope','definition','periods','rows','document_id','note_id','table_locator')
    if any(k not in data for k in required): raise ValueError('주석 데이터셋 필수 메타데이터 부족')
    if data['topic'] not in TOPICS:raise ValueError('주석 분류 확인 필요')
    if data['unit'] not in UNITS and data['unit'] not in ('%','배','명'):
        raise ValueError('단위는 원/천원/백만원/억원/%/배/명 중 선택')
    if data['scope'] not in ('CFS','OFS'):raise ValueError('연결/별도 구분 필요')
    if not data['definition'].strip():raise ValueError('집계 기준을 명시하십시오.')
    if not 1<=len(data['periods'])<=40 or len(set(data['periods']))!=len(data['periods']):
        raise ValueError('중복 없는 기간 1~40개 필요')
    parsed=[]
    for p in data['periods']:
        if not re.fullmatch(r'20\d{2}(?:Q[1-4])?',p):raise ValueError('기간은 YYYY 또는 YYYYQ1 형식')
        parsed.append((int(p[:4]),int(p[-1]) if 'Q' in p else 4))
    if parsed!=sorted(parsed):raise ValueError('기간은 시간순으로 정렬')
    if any('Q' in p for p in data['periods']) and not all('Q' in p for p in data['periods']):
        raise ValueError('연간과 분기를 한 데이터셋에 혼합할 수 없습니다.')
    if not 1<=len(data['rows'])<=300:raise ValueError('행 1~300개 필요')
    if len(set(r['label'] for r in data['rows']))!=len(data['rows']):raise ValueError('항목 라벨 중복')
    for r in data['rows']:
        if len(r['values'])!=len(data['periods']):raise ValueError('행의 값 개수와 기간 개수 불일치')
        if any(x is not None and (not isinstance(x,(int,float)) or isinstance(x,bool) or not math.isfinite(x)) for x in r['values']):
            raise ValueError('수치는 유한 숫자 또는 null이어야 합니다.')
    if sum(bool(r.get('is_total')) for r in data['rows'])>1:raise ValueError('총계 행은 하나만 지정')
    if data.get('classification_changed') and not data.get('change_note'):
        raise ValueError('분류 변경 시 변경내용 필요')
    return data


def analyse(data,financial_total=None,peer_datasets=None):
    data=validate_dataset(data)
    periods=data['periods'];rows=data['rows'];total=next((r for r in rows if r.get('is_total')),None)
    detail=[r for r in rows if not r.get('is_total')]
    valid_comparison=not data.get('classification_changed',False)
    negative=any(v is not None and v<0 for r in detail for v in r['values'])
    totals=total['values'] if total else [None]*len(periods)
    output=[];anomalies=[]
    for row in detail:
        vals=row['values'];shares=[div(v,totals[i],100) if not negative else None for i,v in enumerate(vals)]
        changes=[]
        for i,value in enumerate(vals):
            old=vals[i-1] if i else None
            change=minus(value,old) if valid_comparison else None
            pct=div(change,abs(old) if old is not None else None,100) if valid_comparison else None
            pp=minus(shares[i],shares[i-1]) if i and valid_comparison else None
            changes.append({'period':periods[i],'amount':change,'rate':pct,'share_pp':pp})
            if pct is not None and abs(pct)>=30 and shares[i] is not None and shares[i]>=5:
                anomalies.append({'label':row['label'],'period':periods[i],'change':change,'rate':pct,'share':shares[i],
                    'direction':'증가' if change>0 else '감소','criterion':'증감률 절대값 ≥30% 및 구성비 ≥5%',
                    'meaning':'해당 항목 증가·감소의 기회/위험 여부는 내용 검토 필요'})
        steps=(int(periods[-1][:4])-int(periods[0][:4]))+(int(periods[-1][-1])-int(periods[0][-1]))/4 if 'Q' in periods[0] else int(periods[-1])-int(periods[0])
        cagr=((vals[-1]/vals[0])**(1/steps)-1)*100 if valid_comparison and steps>0 and vals[0] is not None and vals[-1] is not None and vals[0]>0 and vals[-1]>0 else None
        output.append({'label':row['label'],'values':vals,'shares':shares,'changes':changes,'cagr':cagr})
    checks=[];complete=[]
    for i,p in enumerate(periods):
        available=all(r['values'][i] is not None for r in detail)
        sumval=sum(r['values'][i] for r in detail) if available else None
        diff=minus(sumval,totals[i])
        matched=diff is not None and abs(diff)<=max(1e-6,abs(totals[i])*0.001)
        complete.append(matched)
        checks.append({'period':p,'sum':sumval,'total':totals[i],'difference':diff,'status':'합계 일치' if matched else '총계 미확인' if totals[i] is None else '불일치 또는 세부자료 부족'})
    concentration=[]
    if data['topic'] in ('customer','geography','segment'):
        for i,p in enumerate(periods):
            shares=[r['shares'][i] for r in output]
            concentration.append({'period':p,'hhi':sum(s*s for s in shares) if complete[i] and all(s is not None for s in shares) and not negative else None,
                'largest_known_share':max((s for s in shares if s is not None),default=None),
                'status':'완전 구성비 기준' if complete[i] else '전체 구성 미확인 / HHI 미산출'})
    reconciliation=None
    if financial_total is not None and total and data['unit'] in UNITS:
        amount=totals[-1]
        delta=minus(amount*UNITS[data['unit']] if amount is not None else None,financial_total)
        reconciliation={'note_total_krw':amount*UNITS[data['unit']] if amount is not None else None,'statement_total_krw':financial_total,'difference':delta,
         'status':'일치' if delta is not None and abs(delta)<=max(1,abs(financial_total)*.001) else '불일치 / 집계범위 검토 필요'}
    peers=[]
    for peer in peer_datasets or []:
        compatible=all(peer.get(k)==data.get(k) for k in ('topic','unit','scope','definition','periods')) and not peer.get('classification_changed') and valid_comparison
        peers.append({'title':peer['title'],'comparable':compatible,'reason':'같은 집계 기준' if compatible else '기간·집계기준·단위·범위 중 불일치'})
    return {'title':data['title'],'periods':periods,'unit':data['unit'],'definition':data['definition'],
      'rows':output,'checks':checks,'anomalies':anomalies,'concentration':concentration,
      'cagr_note':'최초/최종 양수 및 비교 가능 기간에만 산출. 분기 자료는 동일 종류 기간값끼리 비교해야 합니다.',
      'reconciliation':reconciliation,'peers':peers,'comparable':valid_comparison,
      'classification_change':data.get('change_note'),
      'source':{'document_id':data['document_id'],'note_id':data['note_id'],'table_locator':data['table_locator']},
      'charts':[
        {'kind':'line','title':data['title']+' 추이','categories':periods,'series':[{'name':r['label'],'values':r['values']} for r in output]},
        {'kind':'stacked100','title':data['title']+' 구성비','categories':periods,'series':[{'name':r['label'],'values':r['shares']} for r in output]},
        {'kind':'heatmap','title':'구성비 변화 (%p)','categories':periods,'series':[{'name':r['label'],'values':[x['share_pp'] for x in r['changes']]} for r in output]},
        {'kind':'pie','title':'최근 기간 구성비','categories':[r['label'] for r in output],'series':[{'name':'구성비','values':[r['shares'][-1] for r in output]}]},
        {'kind':'waterfall','title':'전기 대비 증감','categories':[r['label'] for r in output],'series':[{'name':'증감','values':[r['changes'][-1]['amount'] for r in output]}]},
        {'kind':'bar','title':'최근 기간 항목 비교','categories':[r['label'] for r in output],'series':[{'name':periods[-1],'values':[r['values'][-1] for r in output]}]},
      ],
      'report_structure':{'fact':f'{data["title"]}. 단위 {data["unit"]}, 집계 기준 {data["definition"]}.',
         'change':anomalies,'interpretation':'변화와 다른 주석의 동시 움직임은 원인으로 단정할 수 없습니다.',
         'peer':peers,'opportunity_risk':'증감 방향과 해당 항목의 성격을 함께 확인하십시오.',
         'jaewon':'제품·고객산업·공정의 확인된 연결이 있을 때 대응을 검토하십시오.',
         'followup':['원문 수치·기간·세부항목 중복 확인','분류 변경 및 정정 확인','수치 변화 원인과 완화요인 확인'],
         'source':data['table_locator']}}


def cross_analysis(fin,year,quarter,datasets):
    v=fin.report(year,quarter,'ttm')['values']
    results=[]
    revenue=fin.growth('revenue',year,quarter,'ttm')
    for key,label in [('receivables','매출채권'),('inventory','재고자산')]:
        growth=fin.growth(key,year,quarter,'ttm')
        if growth is not None and revenue is not None:
            results.append({'title':label+'·매출·현금흐름 교차검토','fact':f'{label} 전년 대비 {growth:.1f}%, 매출 {revenue:.1f}%, TTM CFO '+(f'{v["cfo"]/1e8:,.1f}억원' if v["cfo"] is not None else '미확인')+'.',
              'interpretation':'동반 증감은 회수 지연·재고 축적 가능성의 검토 단서입니다. 인과관계는 확인되지 않았습니다.',
              'followup':'채권 연령·평가손실·가동률·회계범위 및 계절성 확인'})
    topics={d['topic'] for d in datasets}
    for required,title,followup in [({'ppe','debt'},'투자·차입·만기','건설중인자산 완공 시점, 가동 개시, 상환 재원 확인'),
        ({'geography','segment'},'지역 매출·사업구조','고객 소재지와 판매법인 소재지 구분 및 해외거점 연결'),
        ({'intangible'},'연구개발·개발비 자산화','연구비 비용처리와 자산화율, 특허 및 사업화 근거 확인'),
        ({'related','guarantee'},'특수관계자 지원·유동성','대여금 회수조건, 보증 중복, 사용가능현금과 만기 확인')]:
        if required<=topics:
            results.append({'title':title,'fact':'관련 주석 데이터셋이 함께 확보되어 있습니다.',
              'interpretation':'동일 시점 자료의 연결 검토가 필요하며 현재 정보로 인과관계를 확정하지 않습니다.',
              'followup':followup})
    return results


def risk_signals(datasets,fin,year,quarter):
    """Only reviewed datasets with explicit totals/units create numeric note alerts."""
    v=fin.report(year,quarter,'ttm')['values'];signals=[]
    latest={}
    for dataset in datasets:
        period=dataset['periods'][-1]
        if int(period[:4])!=year or ('Q' in period and int(period[-1])!=quarter) or ('Q' not in period and quarter!=4):
            continue
        key=(dataset['topic'],dataset['title'],dataset['definition'],dataset['scope'])
        latest[key]=dataset
    for d in latest.values():
        a=analyse(d);factor=UNITS.get(d['unit'])
        for row in a['rows']:
            share=row['shares'][-1];latest=row['values'][-1]
            change=row['changes'][-1]['rate'];label=row['label'];trigger=False
            group='working_capital';severity=65;criterion=''
            if d['topic']=='receivable' and '연체' in label and share is not None:
                trigger=share>=20;criterion='공시된 총채권 대비 연체 구성비 ≥20%'
            elif d['topic']=='inventory' and any(w in label for w in ('평가손실','평가충당')) and share is not None and change is not None:
                trigger=share>=5 and change>=30;criterion='평가손실/충당 구성비 ≥5% & 전기 대비 증가율 ≥30%'
            elif d['topic']=='debt' and re.search(r'12개월|1년\s*이내',label) and factor and latest is not None and v['available_cash'] is not None and latest>0:
                trigger=v['available_cash']/float(latest*factor)<.5
                criterion='검토된 12개월 이내 누적 원금 대비 사용가능현금 <0.5';group='liquidity';severity=80
            elif d['topic']=='guarantee' and ('보증' in label or '담보' in label) and factor and latest is not None and change is not None and v['assets'] is not None:
                trigger=latest*factor>=v['assets']*.1 and change>=50;criterion='총자산 대비 ≥10% & 전기 대비 증가율 ≥50%';group='accounting';severity=70
            if criterion and trigger:
                signals.append({'category':'note_signal','state':'확인','source_type':'기업 공시',
                 'document_id':d['document_id'],'payload':{'code':f'NOTE-{d["note_id"]}-{label}','group':group,'title':d['title']+' / '+label,
                  'severity':severity,'observed':{'latest':latest,'share':share,'growth':change,'unit':d['unit']},'criterion':criterion,
                  'note_id':d['note_id'],'locator':d['table_locator']}})
    return signals


def automatic_datasets(note):
    """Analyse unambiguous explicit-year, explicit-unit rectangular tables automatically.
    Results remain extraction candidates until reviewed. No positional guessing.
    """
    from .parsing import number
    results=[]
    for candidate in propose(note):
        rows=candidate['raw_rows']
        if candidate['merged_cells'] or not candidate['unit_candidate'] or len(rows)<2:continue
        header=rows[0]
        if len(header)<2 or len(header)>12:continue
        periods=[]
        for cell in header[1:]:
            m=re.fullmatch(r'\s*(20\d{2})(?:\s*년(?:말)?)?\s*',cell)
            if not m:break
            periods.append(m.group(1))
        if len(periods)!=len(header)-1 or len(set(periods))!=len(periods):continue
        order=sorted(range(len(periods)),key=lambda i:periods[i]);out=[];bad=False
        for row in rows[1:]:
            if len(row)!=len(header) or not row[0]:bad=True;break
            numeric=[number(v) for v in row[1:]]
            if any(n is None and v.strip() not in ('','-','—') for n,v in zip(numeric,row[1:])):bad=True;break
            out.append({'label':row[0],'values':[numeric[i] for i in order],
                'is_total':bool(re.fullmatch(r'(합계|총계|계)',re.sub(r'\s+','',row[0])))})
        if bad or not out or not candidate['topics']:continue
        data={'title':note['title'],'topic':candidate['topics'][0],'unit':candidate['unit_candidate'],
          'scope':note['scope'],'definition':'원문 집계 기준 검토 필요','periods':[periods[i] for i in order],
          'rows':out,'document_id':note['document_id'],'note_id':note['id'],'table_locator':candidate['locator']}
        try:result=analyse(data)
        except ValueError:continue
        results.append({'data':data,'analysis':result,'status':'자동 추출·정량분석 / 집계 기준 확인 전',
            'not_for_confirmed_ews':True})
    return results
