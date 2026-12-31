'use strict';
const COMPARE_TABS=[['summary','종합 비교'],['business','사업정보'],['people','인력·경영진'],['finance','재무정보'],['fundamental','펀더멘탈'],['valuation','밸류에이션']];
const COMPARE_METRICS={
 summary:['revenue','operating_profit','net_income','operating_margin','revenue_growth','roe','debt_ratio','current_ratio','cfo','capex','fcf','net_debt'],
 finance:[...new Set(['손익계산서','재무상태표','현금흐름표'].flatMap(t=>V2_GROUPS[t].flatMap(g=>g[1])))].filter(k=>k!=='market_cap'&&k!=='price_return'),
 fundamental:[...new Set(['수익성','성장성','안정성','효율성'].flatMap(t=>V2_GROUPS[t].flatMap(g=>g[1])))].filter(k=>!['per','pbr','price_return','revenue','gross_profit','equity','liabilities','current_assets','current_liabilities','cfo','net_income'].includes(k)),
 valuation:['market_cap','close','per','pbr','psr','pcr','ev_ebitda','ev','roe','eps_growth','price_return']
};
const compareState={ids:null,tab:'summary',metrics:{},common:false,data:null,businessView:'segment',peopleView:'employee',summaryView:'financial'};
function compareCompanies(){
 const known=new Set(state.companies.map(c=>c.id));
 if(compareState.ids===null){
  let remembered=[];
  try{remembered=JSON.parse(localStorage.getItem('ci-benchmark-companies-false')||'[]')}catch{}
  compareState.ids=[...new Set(remembered.filter(id=>known.has(id)))].slice(0,5);
  if(!compareState.ids.length&&known.has(state.company))compareState.ids=[state.company];
 }
 return compareState.ids.filter(id=>known.has(id)).map(id=>state.companies.find(c=>c.id===id));
}
function saveCompareSelection(ids){
 compareState.ids=[...new Set(ids)].slice(0,5);
 localStorage.setItem('ci-benchmark-companies-false',JSON.stringify(compareState.ids));
}
function selectCompareCompanies(){
 const ids=$$('input[name="compare-company"]:checked').map(el=>el.value);
 if(ids.length<2||ids.length>5)throw Error('비교할 기업을 2~5개 선택하십시오.');
 saveCompareSelection(ids);
}
function addCompareCompany(id){
 const selected=compareCompanies().map(c=>c.id);
 if(selected.includes(id))return;
 if(selected.length>=5){toast('기업을 추가했습니다. 비교하려면 기존 선택을 해제하십시오.');return}
 saveCompareSelection([...selected,id]);
}
function compareShell(){return heading('기업 비교','')+compareControls(compareCompanies())}
function compareControls(companies){
 const ids=new Set(companies.map(c=>c.id));
 return '<section class="panel compare-controls"><div class="panel-header"><h2>비교 기업 <small>'+ids.size+'/5</small></h2><button data-action="company-add">기업 검색·추가</button></div>'+
 '<div class="compare-company-list">'+state.companies.map(c=>'<label class="compare-company"><input name="compare-company" type="checkbox" value="'+esc(c.id)+'" '+(ids.has(c.id)?'checked':'')+'><span>'+esc(c.name)+'</span></label>').join('')+'</div>'+
 '<div class="compare-actions"><button class="primary" data-action="compare-run">기업 비교</button><button data-action="compare-refresh">자료 다시 수집</button></div></section>'+
 '<nav class="v2-tabs compare-tabs" aria-label="기업 비교 분야">'+COMPARE_TABS.map(([key,label])=>'<button data-compare-tab="'+key+'" class="'+(compareState.tab===key?'selected':'')+'" aria-pressed="'+(compareState.tab===key)+'">'+label+'</button>').join('')+'</nav>';
}
function compareContext(company){return {...v2Context(),company_id:company.id}}
function compareQuery(context){const {company_id,...rest}=context;return new URLSearchParams(rest).toString()}
function compareKey(companies,tab,context=v2Context()){return JSON.stringify([companies.map(c=>c.id),tab,tab==='business'?compareState.businessView:tab==='people'?compareState.peopleView:tab==='summary'?compareState.summaryView:null,context])}
function compareSubtabs(group,options,active){return '<nav class="v2-tabs ui-section-tabs" aria-label="세부 비교 분야">'+options.map(([key,label])=>'<button data-compare-subgroup="'+group+'" data-compare-subview="'+key+'" class="'+(key===active?'selected':'')+'" aria-pressed="'+(key===active)+'">'+label+'</button>').join('')+'</nav>'}
function compareTypes(tab){return tab==='business'?[compareState.businessView==='production'?'production':'business']:tab==='people'?(compareState.peopleView==='executive'?['staff-executives']:['staff-employees','staff-financial']):tab==='valuation'?['market']:tab==='summary'&&compareState.summaryView==='risk'?['debt']:['financial']}
async function compareLoad(company,tab,context,refresh){
 if(!context.demo&&typeof ensureCompanyReady==='function'){const restored=await ensureCompanyReady(company.id);if(restored?.id&&restored.id!==company.id){company=restored;context={...context,company_id:restored.id}}}
 const tasks=compareTypes(tab),peopleView=compareState.peopleView,businessView=compareState.businessView;
 const errors=[],unverified=new Set();
 const names={financial:'재무정보',debt:'채무상환',market:'시세',business:'사업정보',staff:'임직원','staff-employees':'직원','staff-executives':'경영진','staff-financial':'별도 재무정보'};
 // Each company uses the identical chosen scope, period and cutoff. Staff are
 // legally-company-level, so their productivity denominator is separately OFS.
 const staff={...context,scope:'OFS',period:context.period==='annual'?'annual':'ytd'};

 if(!context.demo){
  const jobs=await Promise.allSettled(tasks.map(kind=>v2PrepareRequest(kind==='staff-financial'?'financial':kind,kind.startsWith('staff')?staff:context,refresh)));
  jobs.forEach((r,i)=>{
   const kind=tasks[i],name=names[kind]||kind;
   if(r.status==='rejected'){if(compareFatal(r.reason))throw r.reason;unverified.add(kind);errors.push(name+' 수집 확인 실패: '+r.reason.message)}
   else if(r.value.status!=='completed')errors.push(name+' 일부 미확인'+(r.value.detail?.errors?.length?': '+r.value.detail.errors.join(' · '):''));
  });
  // Failures are isolated by source; confirmed independent jobs remain visible.
 }
 const id=encodeURIComponent(company.id),q=compareQuery(context);
 const out={company,errors};
 const get=async(key,path,kind)=>{if(unverified.has(kind)&&kind!=='financial')return;try{out[key]=await (typeof uiRead==='function'?uiRead(path):api(path))}catch(e){if(compareFatal(e))throw e;errors.push((names[kind]||key)+' 조회 실패: '+e.message)}};
 if(tab==='business'){
  await get('business','/api/v2/business/'+id+'?'+q+'&view='+(businessView==='production'?'production':'overview'),businessView==='production'?'production':'business');
 }else if(tab==='people'){
  await Promise.all([get('staff','/api/v2/disclosures/'+id+'?'+compareQuery(staff)+'&view='+(peopleView==='executive'?'executives':'employees'),peopleView==='executive'?'staff-executives':'staff-employees'),...(tasks.includes('staff-financial')?[get('staffFinancial','/api/v2/financial/'+id+'?'+compareQuery(staff),'staff-financial')]:[])]);
 }else{
  if(tasks.includes('debt'))await get('risk','/api/risk/'+id+'?'+q,'debt');
  else await get('financial','/api/v2/financial/'+id+'?'+q,tab==='valuation'?'market':'financial');
 }
 return out;
}
function compareBasis(c){
 const period=filingPeriods[c.period]||c.period;
 return c.start_year+'~'+c.year+'년 · '+period+(c.period==='annual'?'':' · '+c.quarter+'Q')+' · '+(c.scope==='CFS'?'연결':'별도')+' · 공개 기준 '+c.as_of;
}
function comparePeriodKey(item,row){return item.financial?.period==='annual'?String(row.year??String(row.label).slice(0,4)):row.label}
function compareLabels(all){return [...new Set(all.flatMap(item=>(item.financial?.rows||[]).map(r=>comparePeriodKey(item,r))))].sort((a,b)=>a.localeCompare(b))}
function compareFinancialRow(item,label){return item.financial?.rows.find(r=>comparePeriodKey(item,r)===label)}
function compareFiscalMonths(item){return [...new Set((item.financial?.rows||[]).filter(r=>Object.values(r.values||{}).some(Number.isFinite)).map(r=>Number(r.date?.slice(5,7))).filter(m=>m>=1&&m<=12))].sort((a,b)=>a-b)}
function compareMixedFiscal(all){const annual=all.filter(i=>i.financial?.period==='annual');return new Set(annual.flatMap(compareFiscalMonths)).size>1}
function compareSeriesName(item,mixed){const months=compareFiscalMonths(item);return item.company.name+(mixed&&months.length?' · '+months.join('/')+'월 결산':'')}

function compareMetadata(all,key){return all.find(item=>item.financial?.metrics?.[key])?.financial.metrics[key]||{label:key,unit:''}}
function compareFormat(v,unit){if(v==null||!Number.isFinite(v))return '—';return num(unit==='원'?v/1e8:v,2)+(unit==='원'?'억원':unit==='원/주'?'원/주':unit==='%'?'%':unit?' '+unit:'')}
function compareMetricValue(item,label,key){return compareFinancialRow(item,label)?.values?.[key]??null}
function compareMetricLines(all,key,labels,common=false){
 const meta=compareMetadata(all,key);
 const mixed=compareMixedFiscal(all);
 return all.map(item=>({name:compareSeriesName(item,mixed),unit:v2Units(meta.unit),pointLabels:labels.map(label=>compareFinancialRow(item,label)?.date||label),values:labels.map(label=>{
  if(common&&!all.every(x=>Number.isFinite(compareMetricValue(x,label,key))))return null;
  const v=compareMetricValue(item,label,key);return Number.isFinite(v)?v2Display(v,meta.unit):null;
 }),breaks:labels.map(label=>Boolean(compareFinancialRow(item,label)?.transitions?.[key]))}));
}
function compareChartCard(title,labels,lines){return '<section class="v2-card"><div class="v2-card-head"><h3>'+esc(title)+'</h3></div>'+v2Chart(labels,lines,title,'line')+'<details class="v2-values"><summary>수치 표</summary>'+table(['기업',...labels],lines.map(line=>[line.name+' ('+line.unit+')',...line.values.map(v=>v==null?'—':num(v,2))]))+'</details></section>'}
function compareMetricGraph(all,key,common=false){
 const labels=compareLabels(all),meta=compareMetadata(all,key);
 const lines=compareMetricLines(all,key,labels,common);
 return compareChartCard(meta.label+' 추이',labels,lines);
}
function compareCell(item,row,key,unit){
 const v=row?.values?.[key];
 if(v==null)return '<span class="muted" title="'+esc(row?.valuation_unavailable?.[key]||row?.market_error||'공시 수치 미확인')+'">—</span>';
 return esc(compareFormat(v,unit));
}
function compareFinancialTable(all,keys,label){
 return table(['항목',...all.map(item=>item.company.name)],[['실제 공시 기준일',...all.map(item=>esc(compareFinancialRow(item,label)?.date||'—'))],...keys.map(key=>{
  const meta=compareMetadata(all,key);return [esc(meta.label),...all.map(item=>compareCell(item,compareFinancialRow(item,label),key,meta.unit))];
 })],true);
}
function compareMetricView(all,tab){
 const keys=(COMPARE_METRICS[tab]||[]).filter(key=>all.some(item=>item.financial?.metrics?.[key]));
 if(!keys.length)return empty('재무 비교자료 미확인','');
 const labels=compareLabels(all);
 const last=labels.at(-1);
 const active=keys.includes(compareState.metrics[tab])?compareState.metrics[tab]:keys[0];
 compareState.metrics[tab]=active;
 const first=[...new Set([active,...keys.filter(k=>k!==active)])].slice(0,4);
 const controls='<div class="compare-metric-tools"><label>추이 지표<select id="compare-metric">'+keys.map(key=>'<option value="'+esc(key)+'" '+(key===active?'selected':'')+'>'+esc(compareMetadata(all,key).label)+'</option>').join('')+'</select></label><label class="check"><input type="checkbox" id="compare-common" '+(compareState.common?'checked':'')+'>공통 확인 기간만 표시</label></div>';
 const detailId='compare-metric-charts';
 const fiscal=compareMixedFiscal(all)?'<div class="compare-basis">결산월 상이 · 같은 결산연도의 연간 실적 비교 (기준일은 기업별로 다름)</div>':'';
 return panel('기간별 추이',fiscal+controls+'<div id="'+detailId+'" class="v2-grid">'+first.map(key=>compareMetricGraph(all,key,compareState.common)).join('')+'</div>')+
 panel('기간별 지표 대조', '<div class="compare-metric-tools"><label>상세 기간<select id="compare-period">'+labels.map(label=>'<option '+(label===last?'selected':'')+'>'+esc(label)+'</option>').join('')+'</select></label></div><div id="compare-metric-table">'+compareFinancialTable(all,keys,last)+'</div>')+
 '<details class="panel v2-proof"><summary>기업별 재무 공시 근거</summary><div class="panel-body">'+all.map(item=>'<h3>'+esc(item.company.name)+'</h3>'+[...new Set((item.financial?.rows||[]).flatMap(r=>r.source_ids||[]))].map(sourceBtn).join(' ')).join('')+'</div></details>';
}
function compareRisk(all){
 return panel('재무위험 및 채무상환 비교',table(['기업','통합 위험등급','근거 확보율','우선 확인','30일 현금 충당률','30일 확인분 부족액','단일 사채 즉시상환 가정 부족액','최초 부족 예상 (부분)','최대 부족액 (부분)','근거'],all.map(({company,risk})=>{const b=risk?.debt_intelligence?.bands?.[0]||{},d=risk?.debt_intelligence?.dynamic||{};return [esc(company.name),risk?badge(risk.integrated_grade||risk.grade):'—',Number.isFinite(risk?.coverage)?num(risk.coverage,1)+'%':'—',esc(risk?.headline?.label||'미확인'),b.coverage==null?'미확인':num(b.coverage,2)+'%',b.cash_gap==null?'미확인':num(b.cash_gap/1e8,2)+'억원',b.scenarios?.at(-1)?.gap==null?'미확인':num(b.scenarios.at(-1).gap/1e8,2)+'억원',esc(d.first_gap||'미탐지 / 미확인'),debtMoney(d.max_gap),[...new Set([...(d.source_ids||[]),...(b.source_ids||[]),...(risk?.headline?.document_id?[risk.headline.document_id]:[])])].map(sourceBtn).join(' ')]}),true));
}
function compareValuationSources(all){
 return panel('시세 기준일',table(['기업','기준기간','실제 거래일','시세 출처','확인 상태'],all.flatMap(({company,financial})=>(financial?.rows||[]).slice(-5).map(row=>[company.name,row.label,row.market?.date||'—',row.market?.provider==='FSC'?'금융위원회':row.market?'KRX':'—',row.market?'확인':row.market_error||row.period_status||'미확인']))));
}
function compareProof(point,data){return v2Evidence(point,data)}
function compareBusinessGroup(business,kind){
 const main=business?.business?.find(g=>g.key===kind);
 if(kind!=='segment')return main;
 const product=business?.business?.find(g=>g.key==='product');
 return (product?.years?.at(-1)?.rows?.length||0)>(main?.years?.at(-1)?.rows?.length||0)&&(!main?.years?.at(-1)?.rows?.length||main.years.at(-1).rows.length<=1)?product:main;
}
function compareBusinessMix(all,kind){
 return '<div class="v2-grid">'+all.map(({company,business})=>{
  const group=compareBusinessGroup(business,kind),y=group?.years?.at(-1);
  const rows=y?.rows||[],shares=rows.map(r=>r.share);
  const valid=shares.length&&shares.every(v=>Number.isFinite(v)&&v>=0)&&Math.abs(shares.reduce((a,b)=>a+b,0)-100)<.02;
  const title=company.name+' · '+(group?.label||'매출 구성')+' '+(y?.year||'');
  return '<section class="v2-card"><div class="v2-card-head"><h3>'+esc(title)+'</h3></div>'+(valid?v2Chart(rows.map(r=>r.name),[{name:'매출 비중',unit:'%',values:shares}],title,'pie'):empty('구성비 미확인',''))+'</section>';
 }).join('')+'</div>';
}
function compareProductionCharts(all){
 const periods=[...new Set(all.flatMap(i=>(i.business?.production_series||[]).map(p=>String(p.year))))].sort();
 const observations=new Map();
 for(const {company,business} of all){
  for(const period of business?.production_series||[]){
   for(const r of period.production||[]){
    if(r.metric!=='가동률'||r.unit!=='%'||!r.product||!r.basis||r.report_scope==='미명시'||r.method==='대체 공시'||r.total||!Number.isFinite(r.value))continue;
    const k=JSON.stringify([r.product,r.basis,r.unit,r.report_scope]),label=String(period.year);
    if(!observations.has(k))observations.set(k,new Map());
    const bucket=observations.get(k),point=JSON.stringify([company.id,label]);
    bucket.set(point,bucket.has(point)?null:r.value);
   }
  }
 }
 const charts=[];
 for(const [key,values] of observations){
  // Require at least two companies with unique values in exactly the same period.
  if(!periods.some(p=>all.filter(i=>Number.isFinite(values.get(JSON.stringify([i.company.id,p])))).length>=2))continue;
  const [product,basis,unit,scope]=JSON.parse(key);
  const lines=all.map(i=>({name:i.company.name,unit,values:periods.map(p=>values.get(JSON.stringify([i.company.id,p]))??null)}));
  charts.push(compareChartCard(product+' · '+basis+' · '+scope,periods,lines));
 }
 return charts.length?'<div class="v2-grid">'+charts.join('')+'</div>':'';
}
function compareBusinessRows(all,kind){
 return all.flatMap(({company,business})=>{
  if(!business)return [];
  const group=compareBusinessGroup(business,kind);
  const year=group?.years?.at(-1);
  if(!year?.rows?.length)return [[esc(company.name),esc(year?.year||'—'),esc(group?.label||'—'),'미확인','—','—','—','—']];
  return year.rows.map(r=>[esc(company.name),esc(year.year),esc(group.label),esc(r.name),esc(compareFormat(r.revenue?.value,'원')),esc(compareFormat(r.share,'%')),esc(year.basis||''),compareProof(r.revenue,business)]);
 });
}
function compareStaffCount(p){
 if(!p)return null;
 const sex=s=>{const rows=p.rows.filter(r=>String(r.sexdstn||'').trim().replace(/성$/,'')===s);
  const totals=rows.filter(r=>/^(합계|전체|계)$/.test(String(r.fo_bbm).trim()));
  const chosen=totals.length===1?totals:totals.length>1?[]:new Set(rows.map(r=>r.fo_bbm)).size===rows.length?rows:[];
  const values=chosen.map(r=>v2RawNumber(r.sm));
  return values.length&&values.every(v=>v!=null&&v>=0)?values.reduce((a,b)=>a+b,0):null;
 };
 const m=sex('남'),f=sex('여');return m==null||f==null?null:m+f;
}
function compareStaffValue(item,date,key){
 const p=item.staff?.data?.employees?.find(p=>p.date===date),n=compareStaffCount(p);
 if(key==='staff')return n;
 const f=item.staffFinancial?.rows?.find(r=>r.date===date)?.values;
 const v=f?.[key];return n>0&&Number.isFinite(v)?v/n/1e4:null;
}
function compareBusiness(all,context,view='all'){
 const result=[];
 for(const [key,title] of [['segment','사업부문·제품별 매출'],['geography','사업지역별 매출']]){
  if(view!=='all'&&view!==key)continue;
  result.push(panel(title,compareBusinessMix(all,key)+table(['기업','공시 기간','분류','항목','매출액','비중','공시 기준','근거'],compareBusinessRows(all,key),true)));
 }
 const years=[...new Set(all.flatMap(i=>(i.business?.operations||[]).map(p=>String(p.year))))].sort();
 const rdLines=(key,unit)=>all.map(({company,business})=>({name:company.name,unit,values:years.map(y=>{
  const p=business?.operations?.find(p=>String(p.year)===y);
  const v=p?.rd?.[key]?.value;if(key==='rd_ratio'&&!p?.rd_ratio_verified)return null;
  return Number.isFinite(v)?(unit==='억원'?v/1e8:v):null;
 })}));
 const rdRows=all.flatMap(({company,business})=>(business?.operations||[]).map(p=>[esc(company.name),esc(p.year),esc(compareFormat(p.rd?.rd_total?.value,'원')),p.rd_ratio_verified?esc(compareFormat(p.rd?.rd_ratio?.value,'%')):'—',esc(p.rd_ratio_scope|| (p.rd_ratio_verified?context.scope+' 대조':'미확인')),compareProof(p.rd?.rd_total,business)+' '+compareProof(p.rd?.rd_ratio,business)]));
 if(view==='all'||view==='rd')result.push(panel('연구개발비 · 연간','<div class="v2-grid">'+compareChartCard('연구개발비',years,rdLines('rd_total','억원'))+compareChartCard('검증된 매출 대비 연구개발비율',years,rdLines('rd_ratio','%'))+'</div>'+table(['기업','연도','연구개발비','매출 대비 비율','비율 범위','근거'],rdRows,true)));
 const prod=all.flatMap(({company,business})=>{
  const p=(business?.production_series||[]).at(-1);
  return (p?.production||[]).map(r=>[esc(company.name),esc(p.year),esc(r.branch),esc(r.product),esc(r.site||'—'),esc(r.metric),esc(compareFormat(r.value,r.unit)),esc(r.basis||r.method||''),compareProof(r,business)]);
 });
 if(view==='all'||view==='production')result.push(panel('생산·가동률',compareProductionCharts(all)+table(['기업','공시 기간','사업부문','품목','사업소','지표','수치','산식·기준','근거'],prod,true)));
 return result.join('');
}
function comparePeople(all,context,view){
 if(view==='executive')return executiveCompare(all);
 const result=[];
 const dates=[...new Set(all.flatMap(i=>(i.staff?.data?.employees||[]).map(p=>p.date)))].sort();
 const staffLine=(key,unit)=>all.map(item=>({name:item.company.name,unit,values:dates.map(d=>compareStaffValue(item,d,key))}));
 const staffRows=all.flatMap(item=>(item.staff?.data?.employees||[]).map(p=>[esc(item.company.name),esc(p.date),esc(compareFormat(compareStaffCount(p),'명')),esc(compareFormat(compareStaffValue(item,p.date,'revenue'),'만원/명')),esc(compareFormat(compareStaffValue(item,p.date,'operating_profit'),'만원/명')),sourceBtn(p.source_id)]));
 result.push(panel('임직원 및 생산성 · 별도 법인 기준','<div class="v2-grid">'+compareChartCard('직원수',dates,staffLine('staff','명'))+compareChartCard('1인당 매출 (별도 '+(context.period==='annual'?'연간':'누적')+')',dates,staffLine('revenue','만원/명'))+'</div>'+table(['기업','공시 기간','직원 수','1인당 매출 (별도)','1인당 영업이익 (별도)','근거'],staffRows,true)));

 return result.join('');
}
function compareFatal(e){return e?.status===401||['server_changed','company_not_found'].includes(e?.code)}
async function comparePage(refresh=false,isCurrent=()=>true){
 const companies=compareCompanies(),tab=compareState.tab,base=v2Context(),key=compareKey(companies,tab,base);
 let html=compareShell()+'<div class="compare-basis">'+esc(compareBasis(base))+'</div>';
 if(tab==='summary')html+=compareSubtabs('summary',[['financial','핵심 재무 비교'],['risk','재무위험 비교']],compareState.summaryView);
 if(tab==='business')html+=compareSubtabs('business',[['segment','사업부문'],['geography','사업지역'],['rd','연구개발'],['production','생산·가동률']],compareState.businessView);
 if(tab==='people')html+=compareSubtabs('people',[['employee','직원·생산성'],['executive','경영진 비교']],compareState.peopleView);
 if(companies.length<2)return html+empty('비교 기업을 2개 이상 지정하십시오.','');
 const all=[];let generation=state.serverGeneration;
 const current=()=>isCurrent()&&state.route==='compare'&&compareKey(compareCompanies(),compareState.tab)===key;
 // Sequential company groups avoid overloading the free service and DART API.
 for(const company of companies){
  if(!current())return html;
  try{all.push(await compareLoad(company,tab,{...base,company_id:company.id},refresh))}
  catch(e){if(compareFatal(e))throw e;all.push({company,errors:[e.message]})}
  if(!current())return html;
  if(generation&&state.serverGeneration&&generation!==state.serverGeneration){const e=Error('서버가 다시 시작되어 비교 자료를 다시 연결합니다.');e.code='server_changed';throw e}
  generation=state.serverGeneration;
 }
 if(!current())return html;
 compareState.data={all,tab,key,base};
 const issues=all.filter(item=>item.errors.length);
 if(issues.length)html+='<details class="panel v2-proof"><summary>자료 확인 필요: '+esc(issues.map(i=>i.company.name).join(', '))+'</summary><div class="panel-body">'+issues.map(item=>'<p>'+esc(item.company.name+': '+item.errors.join(' · '))+'</p>').join('')+'</div></details>';
 if(tab==='business')html+=compareBusiness(all,base,compareState.businessView);
 else if(tab==='people')html+=comparePeople(all,base,compareState.peopleView);
 else {if(tab==='summary'&&compareState.summaryView==='risk')html+=compareRisk(all);else html+=compareMetricView(all,tab);if(tab==='valuation')html+=compareValuationSources(all)}
 // Legacy audit-grade annual benchmarking remains available for report creation.
 if(tab==='summary'&&compareState.summaryView==='financial'&&base.period==='annual')html+='<details class="panel compare-legacy"><summary>연간 정밀 비교 · 보고서 작성</summary>'+benchmarkForm()+'</details>';
 return html;
}
document.addEventListener('change',event=>{
 const id=event.target.id,d=compareState.data;if(!d||state.route!=='compare')return;
 if(id==='compare-metric'||id==='compare-common'){
  compareState.metrics[d.tab]=$('#compare-metric').value;compareState.common=$('#compare-common').checked;
  const keys=(COMPARE_METRICS[d.tab]||[]).filter(key=>d.all.some(item=>item.financial?.metrics?.[key]));
  const active=compareState.metrics[d.tab];
  $('#compare-metric-charts').innerHTML=[...new Set([active,...keys])].slice(0,4).map(key=>compareMetricGraph(d.all,key,compareState.common)).join('');
 }
 if(id==='compare-period')$('#compare-metric-table').innerHTML=compareFinancialTable(d.all,COMPARE_METRICS[d.tab].filter(key=>d.all.some(i=>i.financial?.metrics?.[key])),event.target.value);
});

