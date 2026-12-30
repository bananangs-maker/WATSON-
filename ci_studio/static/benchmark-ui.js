'use strict';

function selectedBenchmarkCompanies(){
 const key='ci-benchmark-companies-'+state.demo;
 let remembered=[];
 try{remembered=JSON.parse(localStorage.getItem(key)||'[]')}catch{}
 const active=state.companies.filter(c=>remembered.includes(c.id));
 if(active.length>=2)return active;
 const base=state.companies.find(c=>c.id===state.company);
 return [...(base?[base]:[]),...state.companies.filter(c=>c.id!==state.company)].slice(0,Math.min(3,state.companies.length));
}

function benchmarkForm(){
 return panel('연간 공시 정밀 비교','<div class="panel-body"><div class="filing-filters"><button class="primary" data-action="benchmark-run">공시 근거 비교</button><button data-action="benchmark-fill">미확보 공시 수집</button><button data-action="benchmark-recheck">정정공시 확인</button></div><div id="benchmark-output" aria-live="polite"></div></div>');
}
function benchmarkRequest(){
 const {year,as_of,scope,demo}=ctx();
 const company_ids=compareCompanies().map(c=>c.id);
 if(company_ids.length<2||company_ids.length>5)throw Error('비교 기업을 2~5개 선택하십시오.');
 return {company_ids,as_of,scope,demo,end_year:year,start_year:filingStartYear(year)};
}
function benchmarkValue(value,unit){
 if(value==null)return '—';
 return num(unit==='원'?value/1e8:value,2)+({원:'억원','%':'%',일:'일',톤:'톤'}[unit]||' '+unit);
}

function benchmarkPoint(company,point,unit,label){
 if(!point)return '<span class="muted">—</span>';
 return `<button class="textlink" data-benchmark-id="${esc(company)}" data-benchmark-refs="${esc(point.evidence_ids.join(' '))}"
   data-benchmark-label="${esc(label)}">${esc(benchmarkValue(point.value,unit))}</button>`;
}

function benchmarkView(data,key,commonOnly,year){
 const indicator=data.indicators[key];
 const checks=data.coverage[key];
 const yearIndex=data.years.indexOf(year);
 const coverage=checks[yearIndex];
 const lines=data.companies.map(company=>({name:company.name,
  breaks:company.series.map((row,i)=>Boolean(i&&row.discontinued!==company.series[i-1].discontinued)),
  values:company.series.map((row,i)=>{
  const value=row.metrics[key]?.value;
  return value==null||commonOnly&&!checks[i].common?null:value/(indicator.unit==='원'?1e8:1);
 })}));
 const displayUnit=indicator.unit==='원'?'억원':indicator.unit;
 const available=lines.some(line=>line.values.some(Number.isFinite));
 const scale=indicator.unit==='%'?'%p':indicator.unit;
 const pointLabel=company=>company.name+' '+year+'년 '+indicator.label;
 const cells=data.companies.map(company=>{
  const latest=company.series[yearIndex];
  const point=latest.metrics[key];
  const prior=company.series[yearIndex-1]?.metrics[key];
  const changedBasis=yearIndex>0&&latest.discontinued!==company.series[yearIndex-1].discontinued;
  const change=point&&prior&&!changedBasis?point.value-prior.value:null;
  const rd=company.operations.find(item=>item.year===year)?.rd_ratio_scope;
  const basisHint=key==='official_rd_ratio'&&rd&&data.scope!==rd?'공시 연구개발비율은 '+(rd==='OFS'?'별도':'연결')+' 기준':null;
  const lack=latest.revision_pending?'정정 수치 미확보':basisHint||data.missing[key]||'공식 수치 또는 산식의 필수 입력 미확보';
  return [esc(company.name),benchmarkPoint(company.company_id,point,indicator.unit,pointLabel(company)),
   esc(change==null?'—':signedValue(change,scale==='원'?'억원':scale,scale==='원'?1e8:1)),
   (latest.revision_pending?`<a class="textlink" href="${esc(latest.revision_pending.url)}" target="_blank" rel="noopener noreferrer">${esc(lack)}</a>`:esc(point?(changedBasis?'중단영업 표시 변경 · 전기 변화 미산출':latest.discontinued?'확인 · 중단영업 공시 있음':'확인'):lack))];
 });
 const graph=available?chart(data.years.map(String),lines,indicator.label+' 추이',displayUnit):
  '<p class="small muted">선택한 조건의 공통 관측값이 없습니다. 기업별 확보값 보기에서 보유한 구간을 확인할 수 있습니다.</p>';
 return `<p class="small">${esc(indicator.definition)}</p>${graph}
  <p class="small muted">${checks.map(row=>`${row.year}년 ${row.available}/${data.companies.length}개사`).join(' · ')} · 중단영업 표시가 달라지는 구간은 점선으로 표시합니다.</p>
  ${table(['기업',year+'년 수치','전기 대비','공시 검증'],cells,true)}
  <p class="small muted">선택 기업 중 확인값 ${coverage.available}개${coverage.median==null?'':` · 중앙값 ${benchmarkValue(coverage.median,indicator.unit)}`}</p>`
  +benchmarkAdvancedMatrix(data,year)+benchmarkVariance(data,year)+benchmarkDrivers(data,year)+benchmarkOperating(data,year);
}

function benchmarkAdvancedMatrix(data,year){
 const keys=['revenue_growth','performance_ebitda_margin','gpa','roe','roic_proxy','ppe_turnover','asset_turnover_perf','capex_ocf','net_debt_ebitda_verified'].filter(k=>data.indicators[k]);
 if(!keys.length)return '';
 return '<details class="filing-finding"><summary>선택 기업 정밀 지표 비교</summary><div class="finding-detail">'+table(['기업',...keys.map(k=>esc(data.indicators[k].label))],data.companies.map(c=>[esc(c.name),...keys.map(k=>benchmarkPoint(c.company_id,c.series.find(r=>r.year===year)?.metrics[k],data.indicators[k].unit,c.name+' '+data.indicators[k].label))]),true)+'<p class="small muted">동일 결산 기간 · 선택 범위 검증 수치</p></div></details>';
}
function benchmarkVariance(data,year){
 const labels=[...new Set(data.companies.flatMap(c=>(c.variance||[]).filter(b=>b.year===year).map(b=>b.label)))];
 const panels=labels.map(label=>{
  const rows=data.companies.map(c=>({c,b:(c.variance||[]).find(b=>b.year===year&&b.label===label)})).filter(r=>r.b);
  if(rows.length<2)return '';
  const names=[...new Set(rows.flatMap(r=>r.b.effects.map(e=>e.label)))];
  return '<h3>'+esc(label)+'</h3>'+table(['요인',...rows.map(r=>esc(r.c.name))],[['실제 변동',...rows.map(({c,b})=>benchmarkPoint(c.company_id,{value:b.change,evidence_ids:b.evidence_ids},b.unit,label))],...names.map(n=>[esc(n),...rows.map(({c,b})=>{const e=b.effects.find(e=>e.label===n);return benchmarkPoint(c.company_id,e&&{value:e.amount,evidence_ids:e.evidence_ids},b.unit,label+' '+n)})])],true);
 }).join('');
 return panels?'<details class="filing-finding"><summary>동일 기간 요인별 기여도 비교</summary><div class="finding-detail">'+panels+'</div></details>':'';
}
function benchmarkDrivers(data,year){
 const rows=data.companies.map(company=>{
  const change=company.drivers[year];
  const point=(p,label)=>benchmarkPoint(company.company_id,p&&p, '원',company.name+' '+label);
  return [esc(company.name),esc(change?.classification||'동일 분류 비교표 미확보'),
   point(change&&{value:change.total_change,evidence_ids:change.evidence_ids},'전체 매출 증감'),
   change?.increase?esc(change.increase.name)+' '+point(change.increase,'매출 증가 기여'):'—',
   change?.decrease?esc(change.decrease.name)+' '+point(change.decrease,'매출 감소 기여'):'—'];
 });
 return `<h3>${year}년 사업별 매출 증감</h3>`+
  table(['기업','공시 분류','전체 매출 증감','가장 큰 증가 항목','가장 큰 감소 항목'],rows,true)+
  '<p class="small muted">같은 공시에서 분류와 비교 금액을 확인한 항목입니다. 개별 사업 금액의 합계에는 내부거래 조정이 포함될 수 있습니다.</p>';
}

const projectLabels={contract:'수주총액',backlog:'수주잔고',delivered:'기납품액',investment:'사업보고서 투자액'};

function benchmarkOperating(data,year){
 const matched=data.matched_production[year]||[];
 const matching=matched.map(row=>[esc(row.product),esc(row.basis+' · '+row.unit),...data.companies.map(company=>
  benchmarkPoint(company.company_id,row.values[company.company_id],row.unit,company.name+' '+row.product))]);
 const companyRows=data.companies.flatMap(company=>{
  const items=company.operations.find(row=>row.year===year)?.production||[];
  return items.map(item=>[esc(company.name),esc(item.branch),esc(item.product),esc(item.metric),esc(item.basis),
   benchmarkPoint(company.company_id,item,item.unit,company.name+' '+item.metric)]);
 });
 const projects=data.companies.flatMap(company=>(company.business.find(row=>row.year===year)?.projects||[]).map(p=>[
  esc(company.name),esc(p.title),esc(projectLabels[p.metric]),esc(p.dates.map(([name,value])=>name+' '+value).join(' · ')),
  benchmarkPoint(company.company_id,p,p.unit,company.name+' '+projectLabels[p.metric])
 ]));
 return `<h3>${year}년 생산 조건과 투자·계약</h3>`+
  (matching.length?table(['공시상 동일 품목','같은 산식·단위',...data.companies.map(c=>c.name)],matching,true):
   '<p class="small muted">품목명·단위·가동률 산식이 모두 일치하는 경우에만 같은 행에 배치합니다. 현재 선택에는 확인된 일치 항목이 없습니다.</p>')+
  `<details class="filing-trend-values"><summary>기업별 생산 공시 (${companyRows.length})</summary>`+
  table(['기업','부문','공시 범위','지표','산식','원문 수치'],companyRows,true)+'</details>'+
  `<details class="filing-trend-values" ${projects.length?'open':''}><summary>수주·시설투자 공시 (${projects.length})</summary>`+
  table(['기업','품목·계약·투자','구분','공시 기간','원문 수치'],projects,true)+
  '<p class="small muted">수주총액, 수주잔고, 시설투자 공시액은 각 공시 정의와 통화로 표시합니다. 시설투자 공시액은 현금흐름표 CAPEX와 집계 기준이 다를 수 있습니다.</p></details>';
}

function redrawBenchmark(){
 const output=$('#benchmark-view');
 if(output)output.innerHTML=benchmarkView(state.benchmarkData,$('#benchmark-metric').value,
  $('#benchmark-common-periods').checked,Number($('#benchmark-year').value));
}

async function runBenchmark(request=benchmarkRequest()){
 const result=await api('/api/benchmark',request);
 const output=$('#benchmark-output');
 if(!output||state.route!=='compare')return;
 if(ctx().scope!==request.scope||ctx().as_of!==request.as_of||ctx().year!==request.end_year||filingStartYear(ctx().year)!==request.start_year||JSON.stringify(compareCompanies().map(c=>c.id))!==JSON.stringify(request.company_ids))return;
 state.benchmarkData=result;
 output.innerHTML=`<div class="filing-filters form-line">
   <label>지표<select id="benchmark-metric">${Object.entries(result.indicators).map(([key,value])=>`<option value="${esc(key)}">${esc(value.label)}</option>`).join('')}</select></label>
   <label>상세 연도<select id="benchmark-year">${result.years.map(year=>`<option ${year===request.end_year?'selected':''}>${year}</option>`).join('')}</select></label>
   <button data-action="benchmark-report">이 지표로 보고서 작성</button>
   <label><span><input id="benchmark-common-periods" type="checkbox" checked> 모든 선택 기업이 확인된 연도만 차트에 표시</span></label>
  </div><div id="benchmark-view"></div>`;
 redrawBenchmark();
}

async function saveBenchmarkReport(){
 const data=state.benchmarkData;
 if(!data)throw Error('기업 비교를 먼저 실행하십시오.');
 const ids=data.companies.map(company=>company.company_id);
 const base=ids.includes(state.company)?state.company:ids[0];
 const report=await api('/api/reports',{company_id:base,peer_ids:ids.filter(id=>id!==base),
  start_year:data.years[0],end_year:data.years.at(-1),as_of:data.as_of,scope:data.scope,
  exclude_news:true,sections:['comparison'],benchmark_metric:$('#benchmark-metric').value,
  benchmark_common_only:$('#benchmark-common-periods').checked});
 state.company=base;state.report=report;state.dirty=false;state.route='reports';
 $('#company').value=base;
 await render();
}

async function fillBenchmark(recheck=false){
 if(state.benchmarkCollection)throw Error('비교 기업 공시 수집이 진행 중입니다.');
 const request=benchmarkRequest();
 if(request.demo)throw Error('실제 기업의 공시를 선택하십시오.');
 const count=request.company_ids.length;
 const progress=window.CIProgress.begin(recheck?'비교 기업 정정공시 확인':'비교 기업 공시 수집',{kind:'job',total:count,completed:0});
 const results=[];
 state.benchmarkCollection=true;
 try{
  for(const company_id of request.company_ids){
   const name=state.companies.find(c=>c.id===company_id)?.name||company_id;
   window.CIProgress.update(progress,{detail:name+' · 보관 자료 확인 및 미확보 공시 수집',rows:results,completed:results.length});
   try{
    const {job_id,operation,started_at}=await api('/api/dart/collect/start',{
     company_id,start_year:request.start_year,end_year:request.end_year,scope:request.scope,
     quarter:4,as_of:request.as_of,include_notes:true,include_business:true,only_missing:!recheck,recheck
    });
    let job;
    const deadline=Date.now()+300000;
    do{
     if(Date.now()>=deadline)throw Error('수집 상태 확인 시간이 초과되었습니다. 서버에서 계속 진행될 수 있으니 다시 확인해 주세요.');
     await new Promise(resolve=>setTimeout(resolve,1800));
     if(Date.now()>=deadline)throw Error('수집 상태 확인 시간이 초과되었습니다. 서버에서 계속 진행될 수 있으니 다시 확인해 주세요.');
     job=await api('/api/jobs/'+job_id);
     if((operation&&job.operation!==operation)||(started_at&&job.started_at!==started_at))throw Error('서버 재시작으로 수집 작업이 교체되었습니다. 다시 확인해 주세요.');
     window.CIProgress.update(progress,{detail:name+' · '+(job.detail?.current_year||request.end_year)+'년 공시 확인',rows:results,completed:results.length});
    }while(['running','starting','queued','pending'].includes(job.status));
    if(!['completed','failed','partial','partial_or_pending'].includes(job.status))throw Error('수집 완료 여부를 확인하지 못했습니다. 다시 확인해 주세요.');
    const outcome=job.detail?.results||[];
    const complete=outcome.filter(r=>['collected','reused'].includes(r.status)&&!r.coverage?.gaps?.length&&!r.notes_error&&!r.business?.gaps?.length).length;
    const changed=outcome.filter(r=>r.revision?.changed).length;
    const outstanding=outcome.filter(r=>r.coverage?.gaps?.length||r.reason||r.notes_error||r.business?.gaps?.length);
    const detail=outstanding.map(r=>`${r.year}년 ${(r.coverage?.gaps||[]).join(', ')||r.reason||r.notes_error||r.business.gaps.join(', ')}`).join(' · ');
    const message=job.detail?.reason||`${complete}/${request.end_year-request.start_year+1}개년 확인${recheck?' · 접수번호 변경 '+changed+'건':''}${detail?' · '+detail:''}`;
    results.push({label:name,value:message,error:complete===0});
   }catch(error){
    results.push({label:name,value:error.message,error:true});
    if(error.message.includes('로그인'))throw error;
   }
  }
  await runBenchmark(request);
  window.CIProgress.complete(progress,{title:'비교 공시 수집 처리 완료',rows:results,detail:'미확보 지표와 출처는 비교표에서 확인할 수 있습니다.',minimized:true});
  toast('비교 공시 수집 처리 완료 · 확인 필요 항목은 처리 결과에서 확인하세요.');
 }catch(error){
  window.CIProgress.complete(progress,{title:'비교 공시 수집 확인 필요',rows:results,detail:error.message,error:true});
  throw error;
 }finally{
  state.benchmarkCollection=false;
 }
}

document.addEventListener('change',event=>{
 if(['benchmark-metric','benchmark-year','benchmark-common-periods'].includes(event.target.id))redrawBenchmark();
});
document.addEventListener('click',event=>{
 const button=event.target.closest('[data-benchmark-id]');
 if(!button)return;
 const {benchmarkId,benchmarkRefs,benchmarkLabel}=button.dataset;
 const company=state.benchmarkData?.companies.find(item=>item.company_id===benchmarkId);
 if(company)showModal(benchmarkLabel,table(['항목','기간','공시 수치·단위','원문 위치','접수번호','출처'],
  filingEvidenceRows(benchmarkRefs.split(' '),company.evidence),true),null);
});
