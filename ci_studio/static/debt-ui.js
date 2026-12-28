'use strict';
function debtMoney(x){return x==null?'미확인':num(x/1e8,2)+'억 원'}
function debtPercent(x){return x==null?'미확인':num(x,2)+'%'}
function debtSources(ids){return Array.from(new Set(ids||[])).map(sourceBtn).join(' ')}
function debtGrade(g){return badge(g,['위험','심각','사건 확인'].includes(g)?'red':g==='경계'||g==='주의'?'amber':'')}
function debtRiskSummary(d){
 const b=d.bands?.[0]||{},s=b.scenarios?.at(-1)||{};
 return panel('채무상환 조기경보 (발행회사 별도)', '<div class="panel-body debt-risk-brief">'+debtGrade(d.grade)+
  '<p>30일 확인분 현금 부족액: <strong>'+esc(debtMoney(b.cash_gap))+'</strong> · 단일 사채 즉시상환 가정 부족액: <strong>'+esc(debtMoney(s.gap))+'</strong></p>'+
  liquidityBrief(d.dynamic)+ (d.signals||[]).map(s=>'<div class="debt-signal">'+debtGrade(s.level)+' '+esc(s.title)+' '+debtSources(s.source_ids)+'</div>').join('')+
  '<button data-route="v2-debt">채무상환 상세 보기</button></div>');
}
function debtPanel(d,view="all"){
 const c=d.cash||{},cc=d.consolidated||{},b=d.bands||[],latest=b[0]||{},si=d.inventory_source;
 const kpi=(label,value,meta='',danger=false)=>'<article class="debt-kpi"><span>'+esc(label)+'</span><strong class="'+(danger?'debt-danger':'')+'">'+esc(value)+'</strong><small>'+esc(meta)+'</small></article>';
 const money=debtMoney, pct=debtPercent;
 const deep=typeof deepPanel==='function'?deepPanel(d.deep_analysis,['risk']):'';
 const title='<div class="debt-context"><div>'+debtGrade(d.grade)+' <strong>공개 기준일 '+esc(d.as_of)+'</strong><small>발행회사 별도 기준 · 재무 기준일 '+esc(c.date||'미확인')+'</small></div><div><button data-route="risk">재무위험 보기</button> <button data-v2="retry">공시 갱신</button></div></div>';
 const kpis='<div class="debt-kpis">'+kpi('본사 현금성자산',money(c.cash),c.date||'',c.cash!=null&&latest.due!=null&&c.cash<latest.due)+kpi('연결 현금성자산',money(cc.cash),cc.date||'')+kpi('30일 공시 확인분 상환액',money(latest.due),'정상 일정 + 즉시 상환 공시액',latest.coverage!=null&&latest.coverage<100)+kpi('30일 현금 충당률',pct(latest.coverage),c.available_cash!=null?'사용가능현금':'현금성자산 상한',latest.coverage!=null&&latest.coverage<100)+kpi('30일 확인분 현금 부족액',money(latest.cash_gap),latest.status||'현금과 확인된 채무 비교',latest.cash_gap>0)+kpi('본사 유동비율',pct(c.current_ratio),c.date||'',c.current_ratio!=null&&c.current_ratio<50)+'</div>';
 const signals=d.signals?.length?panel('위험 신호','<div class="panel-body debt-signals">'+d.signals.map(s=>'<div class="debt-signal">'+debtGrade(s.level)+'<strong>'+esc(s.title)+'</strong><span>'+debtSources(s.source_ids)+'</span></div>').join('')+'</div>'):'';
 const horizon=panel('기간별 상환 부담',table(['누적 기간','확인된 상환액 (즉시 부담 포함)','풋옵션 노출 (별도)','현금 충당률','현금 부족액','풋옵션 행사 시 부족액','원문'],b.map(r=>[r.days+'일 이내',money(r.due),money(r.put_exposure),pct(r.coverage),money(r.cash_gap),money(r.stress_gap),debtSources(r.source_ids)]),true));
 const chart=b.some(r=>r.due!=null)?'<div class="v2-grid">'+v2Card('누적 공시 상환액 vs 비교 현금',b.map(x=>x.days+'일'),[{name:'확인된 상환·매입액',unit:'억원',values:b.map(x=>x.due==null?null:x.due/1e8)},{name:'본사 현금성자산',unit:'억원',values:b.map(x=>x.cash_used==null?null:x.cash_used/1e8)}],'bar')+v2Card('현금 충당률',b.map(x=>x.days+'일'),[{name:'현금 충당률',unit:'%',values:b.map(x=>x.coverage)}],'bar')+'</div>':'';
 const scenarioRows=b.flatMap(r=>(r.scenarios||[]).map(s=>[r.days+'일',esc(s.name),badge(s.conditional?'조건부':'공시 확인분',s.conditional?'amber':''),money(s.due),pct(s.coverage),money(s.gap),pct(s.due!=null&&r.equity>0?s.due/r.equity*100:null),debtSources([...(s.source_ids||[]),...(c.source_ids||[])])]));
 const scenarios=panel('시나리오별 조기경보', '<div class="panel-body"><p class="small">즉시 상환 민감도는 계약 발동 확률이 아닌 규모 비교입니다. '+esc(latest.cash_basis||'비교 현금 미확인')+' 기준. 0원은 확인 가능한 사채만의 부족액입니다.</p></div>'+table(['기간','시나리오','성격','상환 요구액','충당률','현금 부족액','자기자본 대비','근거'],scenarioRows,true));
 const cashflow=panel('영업현금흐름 민감도',table(['기간','TTM CFO 일할 추정','공시 확인분 + 추정 CFO 부족액','공시 미사용 약정한도','한도 전액 인출 가정 부족액'],b.map(r=>[r.days+'일',money(r.expected_cfo),money(r.cfo_sensitivity_gap),money(r.confirmed_credit_line),money(r.funding_sensitivity_gap)]),true)+'<div class="panel-body small muted">CFO는 단순 추정이며 실제 재원 및 즉시 상환 가능액이 아닙니다. 공시 약정한도는 인출 전 재원과 구분하며 기한이익 상실·미지급 공시 이후에는 인출 가능성을 가정하지 않습니다. '+debtSources(c.source_ids)+'</div>');
 const immediate=d.immediate?.length?panel('즉시 상환 부담 · 이후 이행 확인 필요',table(['발생일','회차','공시 사유','공시 원리금/원금','근거'],d.immediate.map(x=>[esc(x.date),esc(x.kind+' '+x.round+'회'),esc(x.basis),money(x.amount),sourceBtn(x.source_id)]),true)):'';
 const clauses=panel('계약상 기한이익 상실 검토',d.contract_clauses?.length?table(['회차','발생 조건 후보','발동 방식 후보','구제기간','잠재 원금','충족 여부','공시 원문'],d.contract_clauses.map(x=>[esc(x.kind+' '+x.round+'회'),esc(x.label),esc(x.activation),x.grace_days==null?'미확인':x.grace_days+'일',money(x.amount),esc(x.status),'<details><summary>원문 발췌</summary><p>'+esc(x.excerpt)+'</p></details>'+sourceBtn(x.source_id)+debtSources(x.event_source_ids)]),true):empty('계약상 기한이익 상실 조항 확인 필요','미확인 계약에 대해서는 자동 상환 의무를 가정하지 않습니다.'));
 const cross=panel('교차 채무불이행 · 연결 검토 후보',d.cross_edges?.length?table(['선행 채무','영향 채무','발생 기준액','구분','검토 상태','근거'],d.cross_edges.map(e=>[esc(e.from.join(' '))+'회',esc(e.to.join(' '))+'회',money(e.threshold),esc(e.condition==='cross_default'?'교차 불이행':'교차 기한이익 상실'),esc(e.status),sourceBtn(e.source_id)]),true):empty('확인 가능한 회차 간 연결 없음','미확인 연결의 연쇄 상환액은 산출하지 않습니다.'));
 const termFields=panel('회차별 추가 계약정보 · 원문 확인',d.instruments?.length?table(['회차','표면·만기 이자율','콜옵션','상환할증','재무약정','담보·보증','공시 이력'],d.instruments.map(x=>{const t=x.terms||{},f=t.contract_fields||{};return [esc(x.kind+' '+x.round+'회'),pct(f.coupon_rate)+' / '+pct(f.maturity_rate),esc(f.call_option||'미확인'),esc(f.redemption_premium||'미확인'),esc(f.covenant||'미확인'),esc(f.security||'미확인'),(t.history||[]).map(h=>esc(h.published_on)+' '+sourceBtn(h.source_id)).join('<br>')||'미확인']}),true):empty('계약조건 확인 필요',''));
 const inventory=panel('회차별 미상환 사채'+(si?' · '+si.reference_date:''),d.instruments?.length?table(['회차','발행일','발행 액면','미상환 액면','만기','풋옵션','최초 청구 가능일','다음 청구 가능일','상태','공시 근거'],d.instruments.map(x=>[esc(x.kind+' '+x.round+'회'),esc(x.issue_date),money(x.face),money(x.balance),esc(x.maturity),esc(x.put_status),esc(x.first_put||'—'),esc(x.next_put||'—'),esc(x.credit_status||'—'),sourceBtn(x.source_id)+(x.terms?' '+sourceBtn(x.terms.source_id):'')+(x.credit_source_id?' '+sourceBtn(x.credit_source_id):'')]),true):empty('미상환 사채 원문 확인 필요',''));
 const schedule=panel(d.events?.some(e=>['default','rehabilitation','bankruptcy'].includes(e.event_type))?'채무 일정 · 회생절차 등 후속 공시 확인 필요':'채무 일정',d.scheduled?.length?table(['예정일','회차','공시 기준','금액','근거'],d.scheduled.map(x=>[esc(x.date),esc(x.kind+' '+x.round+'회'),esc(x.basis),money(x.amount),sourceBtn(x.source_id)]),true):empty('확정 가능한 상환 일정 없음','공시 원문 미확인 시 금액을 0으로 표시하지 않습니다.'));
 const scheduleGroups=Object.entries(d.schedule_groups||{}).map(([k,rows])=>'<details class="panel debt-limits" '+(k==='month'?'open':'')+'><summary>'+({month:'월별',quarter:'분기별',year:'연도별'}[k]||esc(k))+' 상환 부담</summary>'+table(['기간','확인된 예정액','풋옵션 가능액 (대안)','기한이익 상실·미지급 공시액','근거'],rows.map(r=>[esc(r.period),money(r.scheduled),money(r.put),money(r.immediate),debtSources(r.source_ids)]),true)+'</details>').join('');
 const loan=panel('전체 차입금 보완 지표 · 별도 공시',table(['재무 기준일','단기차입금','유동성장기차입금','12개월 만기 원금 (공시 합계)'],[[esc(c.date||'미확인'),money(c.short_debt),money(c.current_long_debt),money(c.debt_due_12m)]],true)+'<div class="panel-body small muted">회차별 사채 원금과 회계 장부금액·전체 만기 합계를 단순 합산하지 않습니다. '+debtSources(c.source_ids)+'</div>');
 const puts=d.puts?.length?panel('조기상환청구권 스트레스 시나리오',table(['다음 청구 가능일','회차','잔여 원금 노출액','상태','근거'],d.puts.map(x=>[esc(x.date),esc(x.kind+' '+x.round+'회'),money(x.amount),esc(x.status),sourceBtn(x.source_id)]),true)):'';
 const past=d.past?.length?panel('기한 경과 일정 · 이행 확인 필요',table(['기한','회차','금액','상태','근거'],d.past.map(x=>[esc(x.date),esc(x.kind+' '+x.round+'회'),money(x.amount),esc(x.status),sourceBtn(x.source_id)]),true)):'';
 const events=[...(d.events||[]).map(e=>({date:e.published_on,occurred:e.occurred_at,name:e.title,detail:(e.debt_details?.unpaid_total!=null?'미지급 원리금 '+money(e.debt_details.unpaid_total)+' · ':'')+(e.debt_details?.cause||e.evidence||''),source_id:e.source_id,level:['default','rehabilitation','bankruptcy'].includes(e.event_type)?'사건 확인':'심각'})),...(d.notices||[]).filter(n=>!n.breach).map(n=>({date:n.published_on,name:n.title,detail:'',source_id:n.source_id,level:'주의'}))].sort((a,b)=>String(b.date).localeCompare(String(a.date)));
 const timeline=panel('수시공시 조기경보',events.length?table(['공개일','발생일','공시','등급','내용','근거'],events.map(x=>[esc(x.date),esc(x.occurred||'미확인'),esc(x.name),debtGrade(x.level),esc(x.detail),sourceBtn(x.source_id)]),true):empty('확인된 위험 공시 없음',''));
 const replay=panel('과거 시점 검증 · 당시 공개 자료만 사용',d.replay?.length?table(['공개 기준일','위험 판정','본사 현금','90일 내 상환액','충당률','30일 확인분 부족액','단일 사채 민감도 부족액','부분 추정 최초 부족일','부분 추정 최대 부족액','위험 신호'],d.replay.map(r=>[esc(r.date),debtGrade(r.grade),money(r.cash),money(r.due_90),pct(r.coverage_90),money(r.gap_30),money(r.stress_gap_30),esc(r.dynamic?.first_gap||'미탐지 / 미확인'),money(r.dynamic?.max_gap),r.signals.map(s=>esc(s.title)+' '+debtSources(s.source_ids)).join('<br>')]),true):empty('검증 가능한 보존 공시 없음',''));
 const limits='<details class="panel debt-limits"><summary>자료 범위 및 산출 기준</summary><div class="panel-body"><p>회차별 미상환 자료 '+esc(d.coverage.count)+'건 · 발행 조건 '+esc(d.coverage.terms)+'건 · 풋옵션 확인 '+esc(d.coverage.put_known)+'건</p>'+d.limitations.map(t=>'<p>'+esc(t)+'</p>').join('')+'</div></details>';
 if(view==='상환 개요')return title+deep+kpis+signals+immediate+chart+horizon+limits;
 if(view==='만기 일정'){
  const items=(d.instruments||[]).filter(x=>x.balance!=null),top=[...items].sort((a,b)=>b.balance-a.balance).slice(0,12);
  const months=d.schedule_groups?.month||[];
  const cards=(top.length?v2Card('미상환 원금 상위 회차',top.map(x=>x.kind+' '+x.round+'회'),[{name:'미상환 원금',unit:'억원',values:top.map(x=>x.balance/1e8)}],'bar','잔액이 확인된 회차 중 상위 12개 · 전수는 상세표'):'')+
    (months.length?v2Card('월별 상환 일정',months.map(x=>x.period),[{name:'확정 예정액',unit:'억원',values:months.map(x=>x.scheduled==null?null:x.scheduled/1e8)},{name:'풋옵션 가능액 (대안)',unit:'억원',values:months.map(x=>x.put==null?null:x.put/1e8)}],'bar','확정 예정액과 풋옵션 대안은 별도이며 단순 합산하지 않음'):'');
  return title+(cards?'<div class="v2-grid">'+cards+'</div>':'')+loan+inventory+schedule+scheduleGroups+past+limits;
 }
 if(view==='계약·풋옵션'){
  const items=(d.puts||[]).filter(x=>x.amount!=null).slice(0,12);
  return title+(items.length?'<div class="v2-grid">'+v2Card('조기상환청구권 원금 노출',items.map(x=>x.kind+' '+x.round+'회'),[{name:'잔여 원금 노출',unit:'억원',values:items.map(x=>x.amount/1e8)}],'bar','행사 가능액이며 실제 행사 확정액 아님 · 세부 일정은 표 참고')+'</div>':'')+puts+clauses+cross+termFields+limits;
 }
 if(view==='현금흐름 시나리오')return title+liquidityPanel(d.dynamic)+scenarios+cashflow+limits;
 if(view==='위험·검증')return title+deep+signals+immediate+(events.length?panel('수시공시 조기경보','<div class="panel-body ui-timeline">'+events.map(x=>'<article><time>'+esc(x.date||'미확인')+'</time><div><h3>'+esc(x.name)+'</h3>'+debtGrade(x.level)+(x.occurred?'<small>발생일 '+esc(x.occurred)+'</small>':'')+(x.detail?'<details><summary>공시 내용</summary><p>'+esc(x.detail)+'</p></details>':'')+sourceBtn(x.source_id)+'</div></article>').join('')+'</div>'):timeline)+replay+limits;
 return title+deep+liquidityPanel(d.dynamic)+kpis+signals+immediate+horizon+chart+scenarios+cashflow+loan+inventory+schedule+scheduleGroups+puts+clauses+cross+termFields+past+timeline+replay+limits;
}


function liquidityBrief(d){
 if(!d)return '';
 return '<p>최초 부족 예상(부분 추정): <strong>'+esc(d.first_gap||'산출 불가 / 분석 범위 내 미탐지')+'</strong> · 최대 부족액: <strong>'+esc(debtMoney(d.max_gap))+'</strong> · 전체 부족액: 산출 불가</p>'+debtSources(d.source_ids);
}
function liquidityStructure(d){
 const c=d.contractual||{},bins=d.bins||[],assets=d.assets||[];
 const y=xs=>xs.map(x=>x==null?null:x/1e8);
 const bandCharts=bins.length?'<div class="v2-grid">'+v2Card('사채 만기구조 · 확인 원금·사건 금액',bins.map(b=>b.label),[{name:'정상 상환',unit:'억원',values:y(bins.map(b=>b.normal))},{name:'이미 발표된 즉시 부담',unit:'억원',values:y(bins.map(b=>b.actual))}],'bar')+v2Card('풋옵션 별도 노출 · 대안',bins.map(b=>b.label),[{name:'조건부 풋옵션 (정상 일정과 중복)',unit:'억원',values:y(bins.map(b=>b.put))}],'bar')+'</div>':'';
 const noteRows=(c.tables||[]).flatMap(t=>t.rows.flatMap(r=>r.bands.map(b=>[esc(r.name+' · '+t.basis),esc(b.label),esc(b.start?b.start+' ~ '+(b.end||'이후'):'기준일 미확인'),debtMoney(b.amount),esc(b.raw+' '+b.unit),sourceBtn(b.source_id)])));
 return panel('금융부채 계약상 만기 구간', '<div class="panel-body"><p>공시 재무 기준일 '+esc(c.reference_date||'미확인')+' · 공개일 '+esc(c.published_on||'미확인')+'</p><p class="small muted">'+esc(c.status||'원문 미확인')+' · 현재 사채 일정에 중복 합산하지 않습니다.</p>'+debtSources(c.source_ids)+'</div>'+
 (c.horizons?.length?table(['보고일 기준 누적','최소 금액','최대 금액','확정 구간','보고일 현금 기준 부족 범위'],c.horizons.map(h=>[h.days+'일',debtMoney(h.lower),debtMoney(h.upper),h.exact==null?'세부 만기 미확인':debtMoney(h.exact),debtMoney(h.gap_lower)+' ~ '+debtMoney(h.gap_upper)]),true):empty('세부 구간 합계 미확인','공시 구간이 포괄적이면 월할하지 않습니다.'))+
 (c.forward_bounds?.length?table(['분석일 이후','기존 공시 일정 최소','기존 공시 일정 최대','현재 잔존 상환액'],c.forward_bounds.map(h=>[h.days+'일',debtMoney(h.scheduled_lower),debtMoney(h.scheduled_upper),'미확인']),true):'')+
 (noteRows.length?'<details class="debt-limits"><summary>원문 만기 구간 및 채무 유형</summary>'+table(['채무 유형','공시 표기','해당 시점 구간','계약상 금액','원문 값·단위','공시 근거'],noteRows,true)+'</details>':''))+
 bandCharts+
 panel('사채 상환구간 · 분석일 기준',bins.length?table(['기간','정상 원금','실제 사건 부담','풋옵션 대안','원문'],bins.map(b=>[esc(b.label),debtMoney(b.normal),debtMoney(b.actual),debtMoney(b.put),debtSources(b.source_ids)]),true):empty('상환 일정 미확인',''))+
 panel('유동자산 현금화 및 영업 지급',table(['항목','공시 금액','구분','가용 재원 판단','공시 근거'],assets.map(a=>[esc(a.label),debtMoney(a.amount),esc(a.status),esc(a.basis),debtSources(d.source_ids)]),true));
}
function liquidityResults(d){
 const base=d.scenarios?.[0]||{},partial=d.partial||{},h=base.horizons||[],all=d.scenarios||[];
 const k=(label,value,meta,danger=false)=>'<article class="debt-kpi"><span>'+esc(label)+'</span><strong class="'+(danger?'debt-danger':'')+'">'+esc(value)+'</strong><small>'+esc(meta)+'</small></article>';
 const toSeries=(key,label)=>({name:label,unit:'억원',values:h.map(x=>x[key]==null?null:x[key]/1e8)});
 const series=all.filter(x=>x.horizons?.length).map(x=>({name:x.name,unit:'억원',values:h.map(t=>{const p=x.horizons.find(z=>z.days===t.days);return p?p.balance/1e8:null})}));
 const source=d.source_ids||[];
 return '<div class="debt-kpis">'+k('전체 30일 자금 부족액','산출 불가','전체 잔존 만기·실제 현금흐름 미확인')+k('최초 부족 예상 (부분)',base.first_gap||'미탐지 / 미확인','기본 시나리오 · 추정',!!base.first_gap)+k('최대 부족액 (부분)',debtMoney(base.max_gap),'365일 내 · 추정',base.max_gap>0)+k('기초 비교 현금',debtMoney(d.opening_cash),d.cash_basis||'')+k('30일 확인분 현금 부족액',debtMoney(d.summary?.partial_gap_30),'순영업현금흐름 제외',d.summary?.partial_gap_30>0)+k('분석 기준일',d.as_of||'미확인','재무 기준일 '+(d.cash_date||'미확인'))+'</div>'+
 (h.length?'<div class="v2-grid">'+v2Card('누적 가용 상환재원 vs 상환의무 · 부분 추정',h.map(t=>t.days+'일'),[toSeries('resources','순가용재원'),toSeries('due','사채 상환액')],'line')+v2Card('예상 현금잔액 및 부족액 · 부분 추정',h.map(t=>t.days+'일'),[toSeries('balance','예상 잔액'),{...toSeries('gap','부족액'),color:'var(--red)'}],'line')+v2Card('시나리오별 현금잔액',h.map(t=>t.days+'일'),series,'line')+v2Card('재원 구성 · 365일', ['기초 현금','추정 순영업현금흐름','가정 차환'],[{name:'재원 / 순유출',unit:'억원',values:[d.opening_cash,h.at(-1).estimated_cfo,h.at(-1).funding].map(x=>x==null?null:x/1e8)}],'bar')+'</div>':'')+
 panel('기간별 유동성 갭 · 부분 추정',h.length?table(['기간','누적 상환액','순가용재원','예상 잔액','부족액','커버리지','상환 가능 규모 (추정)','사채 만기 집중도','전체 부족액'],h.filter(x=>x.days>0).map(x=>[x.days+'일',debtMoney(x.due),debtMoney(x.resources),debtMoney(x.balance),x.gap>0?'<strong class="debt-danger">'+debtMoney(x.gap)+'</strong>':debtMoney(x.gap),debtPercent(x.coverage),debtMoney(x.capacity),debtPercent(d.concentration?.[x.days]),'산출 불가']),true):empty('부분 분석 산출 불가',esc(partial.reason||'')))+
 (d.overdue?.length?panel('기한 경과 약정 · 잔여액 미확인',table(['회차','원래 약정액 (잔액 아님)','확인 상태','공시 근거'],d.overdue.map(r=>[esc(r.kind+' '+r.round+'회'),debtMoney(r.amount),esc(r.status),debtSources([r.source_id,...(r.event_source_ids||[])])]),true)+'<div class="panel-body small muted">이행 여부·실제 남은 금액이 확인되지 않으므로 기본 상환액에는 일괄 가산하지 않습니다. 잔여 원금 내에서 즉시 상환한다고 가정한 최대 부족액: '+debtMoney(d.overdue_sensitivity?.max_gap)+' (부분 추정)</div>'):'')+
 panel('스트레스 테스트 비교 · 최대 365일',table(['시나리오','분류','최초 부족 예상','최대 부족액','365일 충당률','가정 및 범위'],all.map(x=>[esc(x.name),badge(x.status,x.status==='미확인'?'amber':''),esc(x.first_gap||'미탐지 / 미확인'),debtMoney(x.max_gap),debtPercent(x.horizons?.at(-1)?.coverage),esc(x.assumption)]),true)+ '<div class="panel-body small muted">'+(d.limitations||[]).map(x=>'<p>'+esc(x)+'</p>').join('')+debtSources(source)+'</div>');
}
function liquidityPanel(d,mode='all'){
 if(!d)return '';
 if(mode==='structure')return liquidityStructure(d);
 const s=d.settings||{},fields=[['cfo_decline','순영업현금흐름 악화율 (%)',100],['collection_delay_days','채권 회수 지연 (일)',365],['refinance_pct','기본 차환율 가정 (%)',100],['put_pct','풋옵션 행사율 (%)',100],['receivable_recovery_pct','채권 회수율 가정 (%) · 0=미설정',100],['receivable_days','기본 회수 예정일 (이후 일수)',365]];
 const controls=panel('동태적 유동성 · 가정 설정','<div class="panel-body"><div class="v2-inputs liquidity-inputs">'+fields.map(([key,label,max])=>'<label>'+esc(label)+'<input id="liq-'+key+'" type="number" min="0" max="'+max+'" step="'+(key.endsWith('days')?'1':'0.1')+'" value="'+esc(s[key]??0)+'"></label>').join('')+'</div><button class="primary" data-v2="liquidity-run">시나리오 적용</button><p class="small muted">가정은 현재 화면의 민감도 분석에만 적용됩니다. 순영업현금흐름과 개별 채권 회수는 각각 별도 모델입니다.</p></div>');
 return controls+'<div id="liquidity-results">'+liquidityResults(d)+'</div>'+(mode==='all'?liquidityStructure(d):'');
}
async function liquidityRun(){
 const keys=['cfo_decline','collection_delay_days','refinance_pct','put_pct','receivable_recovery_pct','receivable_days'],payload={as_of:v2Context().as_of,demo:state.demo};
 for(const key of keys){const el=document.getElementById('liq-'+key);if(!el||el.value===''||!el.checkValidity())throw Error('시나리오 설정 범위를 확인해 주십시오.');payload[key]=Number(el.value)}
 const context=JSON.stringify(v2Context()),route=state.route,tab=v2State.tabs[route];
 const d=await api('/api/v2/liquidity/'+encodeURIComponent(state.company),payload);
 if(context!==JSON.stringify(v2Context())||route!==state.route||tab!==v2State.tabs[route])return;
 const target=document.getElementById('liquidity-results');if(target)target.innerHTML=liquidityResults(d);
}
