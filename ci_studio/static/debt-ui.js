'use strict';
function debtMoney(x){return x==null?'—':num(x/1e8,2)+'억 원'}
function debtPercent(x){return x==null?'—':num(x,2)+'%'}
function debtSources(ids){return Array.from(new Set(ids||[])).map(sourceBtn).join(' ')}
function debtGrade(g){return badge(g,['심각','사건 확인'].includes(g)?'red':g==='경계'||g==='주의'?'amber':'')}
function debtRiskSummary(d){
 return panel('채무상환 위험 (발행회사 별도)', '<div class="panel-body debt-risk-brief">'+debtGrade(d.grade)+
  (d.signals||[]).map(s=>'<div class="debt-signal">'+debtGrade(s.level)+' '+esc(s.title)+' '+debtSources(s.source_ids)+'</div>').join('')+
  '<button data-route="v2-debt">채무상환 위험 상세</button></div>');
}
function debtPanel(d){
 const c=d.cash||{},cc=d.consolidated||{},b=d.bands||[],latest=b[0]||{},si=d.inventory_source;
 const kpi=(label,value,meta='',danger=false)=>'<article class="debt-kpi"><span>'+esc(label)+'</span><strong class="'+(danger?'debt-danger':'')+'">'+esc(value)+'</strong><small>'+esc(meta)+'</small></article>';
 const money=debtMoney, pct=debtPercent;
 const title='<div class="debt-context"><div>'+debtGrade(d.grade)+' <strong>공개 기준일 '+esc(d.as_of)+'</strong><small>발행회사 별도 기준 · 재무 기준일 '+esc(c.date||'미확인')+'</small></div><button data-v2="retry">공시 갱신</button></div>';
 const kpis='<div class="debt-kpis">'+kpi('본사 현금성자산',money(c.cash),c.date||'',c.cash!=null&&latest.due!=null&&c.cash<latest.due)+kpi('연결 현금성자산',money(cc.cash),cc.date||'')+kpi('30일 내 확인된 원금·매입액',money(latest.due),'공시 일정',latest.coverage!=null&&latest.coverage<100)+kpi('30일 현금 충당률',pct(latest.coverage),c.available_cash!=null?'사용가능현금':'현금성자산 상한',latest.coverage!=null&&latest.coverage<100)+kpi('30일 현금 부족액',money(latest.cash_gap),'현금만을 기준으로 비교',latest.cash_gap>0)+kpi('본사 유동비율',pct(c.current_ratio),c.date||'',c.current_ratio!=null&&c.current_ratio<50)+'</div>';
 const signals=d.signals?.length?panel('위험 신호','<div class="panel-body debt-signals">'+d.signals.map(s=>'<div class="debt-signal">'+debtGrade(s.level)+'<strong>'+esc(s.title)+'</strong><span>'+debtSources(s.source_ids)+'</span></div>').join('')+'</div>'):'';
 const horizon=panel('기간별 상환 부담',table(['누적 기간','확인된 원금·매입액','풋옵션 노출 (별도)','현금 충당률','현금 부족액','풋옵션 행사 시 부족액','원문'],b.map(r=>[r.days+'일 이내',money(r.due),money(r.put_exposure),pct(r.coverage),money(r.cash_gap),money(r.stress_gap),debtSources(r.source_ids)]),true));
 const chart=b.some(r=>r.due!=null)?'<div class="v2-grid">'+v2Card('누적 상환액 vs 본사 현금',b.map(x=>x.days+'일'),[{name:'확인된 상환·매입액',unit:'억원',values:b.map(x=>x.due==null?null:x.due/1e8)},{name:'본사 현금성자산',unit:'억원',values:b.map(()=>c.cash==null?null:c.cash/1e8)}],'bar')+v2Card('현금 충당률',b.map(x=>x.days+'일'),[{name:'현금 충당률',unit:'%',values:b.map(x=>x.coverage)}],'bar')+'</div>':'';
 const inventory=panel('회차별 미상환 사채'+(si?' · '+si.reference_date:''),d.instruments?.length?table(['회차','발행일','발행 액면','미상환 액면','만기','풋옵션','최초 청구 가능일','다음 청구 가능일','상태','공시 근거'],d.instruments.map(x=>[esc(x.kind+' '+x.round+'회'),esc(x.issue_date),money(x.face),money(x.balance),esc(x.maturity),esc(x.put_status),esc(x.first_put||'—'),esc(x.next_put||'—'),esc(x.credit_status||'—'),sourceBtn(x.source_id)+(x.terms?' '+sourceBtn(x.terms.source_id):'')+(x.credit_source_id?' '+sourceBtn(x.credit_source_id):'')]),true):empty('미상환 사채 원문 확인 필요',''));
 const schedule=panel(d.events?.some(e=>['default','rehabilitation'].includes(e.event_type))?'채무 일정 · 회생절차 등 후속 공시 확인 필요':'채무 일정',d.scheduled?.length?table(['예정일','회차','공시 기준','금액','근거'],d.scheduled.map(x=>[esc(x.date),esc(x.kind+' '+x.round+'회'),esc(x.basis),money(x.amount),sourceBtn(x.source_id)]),true):empty('확정 가능한 상환 일정 없음','공시 원문 미확인 시 금액을 0으로 표시하지 않습니다.'));
 const puts=d.puts?.length?panel('조기상환청구권 스트레스 시나리오',table(['다음 청구 가능일','회차','잔여 원금 노출액','상태','근거'],d.puts.map(x=>[esc(x.date),esc(x.kind+' '+x.round+'회'),money(x.amount),esc(x.status),sourceBtn(x.source_id)]),true)):'';
 const past=d.past?.length?panel('기한 경과 일정 · 이행 확인 필요',table(['기한','회차','금액','상태','근거'],d.past.map(x=>[esc(x.date),esc(x.kind+' '+x.round+'회'),money(x.amount),esc(x.status),sourceBtn(x.source_id)]),true)):'';
 const events=[...(d.events||[]).map(e=>({date:e.published_on,name:e.title,detail:e.debt_details?.unpaid_total!=null?'미지급 원리금 '+money(e.debt_details.unpaid_total):e.evidence||e.debt_details?.cause||'',source_id:e.source_id,level:['default','rehabilitation'].includes(e.event_type)?'사건 확인':'심각'})),...(d.notices||[]).filter(n=>!n.breach).map(n=>({date:n.published_on,name:n.title,detail:'',source_id:n.source_id,level:'주의'}))].sort((a,b)=>String(b.date).localeCompare(String(a.date)));
 const timeline=panel('수시공시 조기경보',events.length?table(['공개일','공시','등급','내용','근거'],events.map(x=>[esc(x.date),esc(x.name),debtGrade(x.level),esc(x.detail),sourceBtn(x.source_id)]),true):empty('확인된 위험 공시 없음',''));
 const replay=panel('과거 시점 검증 · 당시 공개 자료만 사용',d.replay?.length?table(['공개 기준일','위험 판정','본사 현금','90일 내 상환액','충당률','위험 신호'],d.replay.map(r=>[esc(r.date),debtGrade(r.grade),money(r.cash),money(r.due_90),pct(r.coverage_90),r.signals.map(s=>esc(s.title)+' '+debtSources(s.source_ids)).join('<br>')]),true):empty('검증 가능한 보존 공시 없음',''));
 const limits='<details class="panel debt-limits"><summary>자료 범위 및 산출 기준</summary><div class="panel-body"><p>회차별 미상환 자료 '+esc(d.coverage.count)+'건 · 발행 조건 '+esc(d.coverage.terms)+'건 · 풋옵션 확인 '+esc(d.coverage.put_known)+'건</p>'+d.limitations.map(t=>'<p>'+esc(t)+'</p>').join('')+'</div></details>';
 return title+kpis+signals+horizon+chart+inventory+schedule+puts+past+timeline+replay+limits;
}
