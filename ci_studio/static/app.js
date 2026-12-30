'use strict';
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state={route:'v2-summary',demo:false,companies:[],company:sessionStorage.getItem('ci-company')||'',report:null,dirty:false,notes:null,activeDataset:null,pending:null,authRequired:false};
const colors=['#1557e8','#6c7a92','#8ba7dc','#222c3e','#aab4c5','#ced8eb'];
const sections=[['overview','기업 개요'],['business','사업 현황'],['financial','재무 현황'],['rd','연구개발 역량'],
 ['technology','기술 경쟁력'],['quality','품질·분석 역량'],['trends','주요 사업동향'],['risks','잠재 위험요인'],
 ['comparison','경쟁력 비교'],['implications','재원산업 경영 시사점']];
const menus=[['v2-summary','기업 요약','grid'],['v2-business','사업정보','building'],['v2-people','인력·경영진','people'],['v2-patents','기술 동향','flask'],['v2-finance','재무정보','bars'],['v2-fundamental','펀더멘탈','bars'],['v2-valuation','밸류에이션','bars'],['risk','재무위험','shield'],['v2-debt','채무상환','clock'],['v2-disclosures','공시 자료','file'],['notes','주석 탐색','book'],['compare','기업 비교','bars'],['reports','보고서·내보내기','file'],['settings','설정','settings']];
const icons={file:'M5 3h10l4 4v14H5z M14 3v5h5 M8 12h8 M8 16h6',grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',building:'M5 21V3h14v18 M9 7h1 M14 7h1 M9 11h1 M14 11h1 M9 15h1 M14 15h1',book:'M12 5v16 M12 5C8 2 4 3 2 4v16c4-1 7-1 10 1 3-2 6-2 10-1V4c-4-1-7-1-10 1',people:'M16 21v-2c0-4-10-4-10 0v2 M11 13a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M20 21v-3c0-2-2-3-3-3',flask:'M9 3h6 M10 3v7L4 20h16l-6-10V3 M8 15h8',check:'M12 2 3 6v6c0 6 9 10 9 10s9-4 9-10V6z M8 12l3 3 5-6',clock:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18 M12 7v6l4 2',bars:'M4 21V10h4v11 M10 21V3h4v18 M16 21V7h4v14',shield:'M12 2 3 6v6c0 6 9 10 9 10s9-4 9-10V6z M12 7v6 M12 16v1',network:'M12 3v6 M5 20v-5h14v5 M12 9v6 M9 3h6v6H9z M2 20h6v3H2z M16 20h6v3h-6z',search:'M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14 M15 15l6 6',settings:'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v3 M12 19v3 M2 12h3 M19 12h3 M5 5l2 2 M17 17l2 2 M5 19l2-2 M17 7l2-2'};
function icon(k){return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[k]||icons.file}"/></svg>`}
function nav(){
 $('#nav').innerHTML=menus.map(([key,label,i],n)=>`${({'v2-summary':'기업 분석','v2-finance':'재무 분석','risk':'위험 관리','v2-disclosures':'자료 탐색','compare':'비교·보고','settings':'관리'}[key]?'<div class="ui-nav-label">'+({'v2-summary':'기업 분석','v2-finance':'재무 분석','risk':'위험 관리','v2-disclosures':'자료 탐색','compare':'비교·보고','settings':'관리'}[key])+'</div>':'')}<button class="nav-item ${state.route===key?'active':''}" data-route="${key}" aria-label="${esc(label)}" ${state.route===key?'aria-current="page"':''}><span class="nav-icon">${icon(i)}</span><span class="nav-label">${label}</span></button>`).join('');
 $('#crumb').textContent=menus.find(x=>x[0]===state.route)?.[1]||'분석';
 $('#filing-years-control').classList.toggle('hidden',!['notes','compare'].includes(state.route)&&!state.route.startsWith('v2-'));
}
function ctx(){return {as_of:$('#asof').value,year:+$('#year').value,quarter:$('#period').value==='annual'?4:+$('#quarter').value,period:$('#period').value,scope:$('#scope').value,exclude_news:true,demo:state.demo}}
function qs(extra={}){return new URLSearchParams({...ctx(),...extra}).toString()}
function filingStartYear(endYear){
 return Math.max(Number($('#year').min),endYear-Number($('#filing-years').value)+1);
}
function companyName(){return state.companies.find(c=>c.id===state.company)?.name||''}
function syncAuthControls(required,authenticated){
 state.authRequired=required===true;
 $('#logout-button')?.classList.toggle('hidden',!(state.authRequired&&authenticated===true));
}
async function api(path,body,method){
 const verb=method||(body?'POST':'GET'),safe=verb==='GET'||(path==='/api/dart/collect/start'&&typeof body?.request_id==='string')||/^(?:\/api\/companies\/[^/]+\/restore|\/api\/v2\/prepare\/[^?]+)(?:\?|$)/.test(path);
 const timeout=path.startsWith('/api/jobs/')?20000:75000;
 const invalidate=verb!=='GET'&&!/^(?:\/api\/companies\/[^/]+\/restore|\/api\/v2\/prepare\/[^?]+)(?:\?|$)/.test(path);if(invalidate&&typeof uiInvalidate==='function')uiInvalidate();
 for(let attempt=0;attempt<(safe?2:1);attempt++){
  const controller=typeof AbortController==='function'?new AbortController():null;
  const opt={method:verb,headers:{}};
  if(controller)opt.signal=controller.signal;
  if(body!==undefined){opt.headers['Content-Type']='application/json';opt.body=JSON.stringify(body)}
  let timer=null,failed;
  try{
   // Race the entire HTTP response (including its body) against a hard deadline.
   // Abort is best-effort; even a fetch/body that ignores it must release the UI.
   const request=(async()=>{
    const r=await fetch(path,opt);
    if(r.status===401)return {r};
    let payload;try{payload=await r.json()}catch(e){if(r.ok)throw e;payload={detail:'서버 응답을 확인하지 못했습니다.'}}
    return {r,payload};
   })();
   const {r,payload}=typeof setTimeout==='function'?await Promise.race([request,new Promise((_,reject)=>{
    timer=setTimeout(()=>{const e=Error('서버 응답 대기 시간이 초과되었습니다. 다시 확인해 주세요.');e.code='request_timeout';reject(e);controller?.abort()},timeout);
   })]):await request;
   const generation=r.headers?.get('X-ARGUS-Generation');
   if(generation&&state.serverGeneration&&generation!==state.serverGeneration&&['/api/v2/','/api/filing-analysis/','/api/risk/','/api/jobs/'].some(prefix=>path.startsWith(prefix))&&r.status!==401){const e=Error('서버가 다시 시작되어 자료를 연결합니다.');e.code='server_changed';throw e}
   if(r.status===401){syncAuthControls(true,false);window.CIStorageLive?.stop();window.CIProgress.suspend();$('#login').classList.remove('hidden');const e=Error('로그인이 필요합니다.');e.status=401;throw e}
   if(!r.ok){const e=Error(typeof payload?.detail==='string'?payload.detail:JSON.stringify(payload?.detail)||'서버 응답을 확인하지 못했습니다.');e.status=r.status;e.code=payload?.code;throw e}
   if(invalidate&&typeof uiInvalidate==='function')uiInvalidate();return payload;
  }catch(e){
   failed=e;
   if(e.name==='AbortError'||controller?.signal.aborted){failed=Error('서버 응답 대기 시간이 초과되었습니다. 다시 확인해 주세요.');failed.code='request_timeout'}
   else if(e instanceof TypeError){failed=Error('서버 연결이 일시적으로 끊겼습니다. 다시 확인해 주세요.');failed.code='network_error'}
   const retryable=['request_timeout','network_error','database_busy'].includes(failed.code)||[502,503,504].includes(failed.status);
   if(!safe||attempt!==0||!retryable)throw failed;
  }finally{if(timer!==null)clearTimeout(timer)}
  if(typeof setTimeout==='function')await new Promise(resolve=>setTimeout(resolve,1200));
 }
}

function toast(text){$('#toast').textContent=text;$('#toast').classList.remove('hidden');clearTimeout(state.toastTimer);state.toastTimer=setTimeout(()=>$('#toast').classList.add('hidden'),4500)}
function heading(title,sub,buttons=''){return `<div class="heading"><div><h1>${esc(title)}</h1>${sub?'<p class="heading-context">'+esc(sub)+'</p>':''}</div><div class="heading-actions">${buttons}</div></div>`}
function panel(title,body,action=''){return `<section class="panel${title==='심층 원인 분석'?' deep-sweep':''}"><div class="panel-header"><h2>${esc(title)}</h2>${action}</div>${body}</section>`}
function empty(title,text,btn=''){return `<div class="empty"><strong>${esc(title)}</strong>${text?'<p>'+esc(text)+'</p>':''}${btn}</div>`}
function badge(text,color=''){return `<span class="pill ${color}">${esc(text)}</span>`}
function num(v,d=1){return v===null||v===undefined?'미확인':Number(v).toLocaleString('ko-KR',{maximumFractionDigits:d})}
const percentKeys=new Set(['capex_ratio','operating_margin','net_margin','ebitda_margin','debt_ratio','current_ratio','quick_ratio','roe','roa','cfo_margin','cogs_ratio','rd_ratio']);
const ratioKeys=new Set(['interest_coverage','net_debt_ebitda','cash_coverage','asset_turnover']);
function metric(v,k){if(v===null||v===undefined)return '<span class="muted">미확인</span>';if(percentKeys.has(k))return num(v)+'%';if(ratioKeys.has(k))return num(v,2)+'배';if(['dso','dio','dpo','ccc'].includes(k))return num(v)+'일';return num(v/1e8)}
function table(headers,rows,raw=false){return `<div class="table-wrap"><table><thead><tr>${headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.length?rows.map(row=>`<tr>${row.map(c=>`<td>${raw?c:esc(c)}</td>`).join('')}</tr>`).join(''):`<tr><td colspan="${headers.length}" class="muted">확인된 자료가 없습니다.</td></tr>`}</tbody></table></div>`}
function sourceBtn(id){return `<button class="textlink" data-source="${esc(id)}">[${esc(id)}] 원문 근거</button>`}
function gradeBadge(g){return badge(g,['심각','경계'].includes(g)?'red':['주의','관심'].includes(g)?'amber':g==='정상'?'green':'')}
function chart(categories,series,title='추이',unit='억원',kind='line',options={}){
 const all=series.flatMap(s=>s.values).filter(v=>v!==null&&v!==undefined&&Number.isFinite(+v)).map(Number);
 if(!all.length)return empty('차트에 필요한 수치가 없습니다.','공식 자료를 수집하거나 확인된 데이터를 등록하십시오.');
 if(kind==='heatmap')return `<div class="heatmap">${table(['항목',...categories],series.map(s=>[esc(s.name),...s.values.map(v=>`<span style="color:${v===null?'var(--argus-heat-null)':v>=0?'var(--argus-heat-positive)':'var(--argus-heat-negative)'}">${num(v)}${v===null?'':'%p'}</span>`)]),true)}</div>`;
 if(kind==='pie'){
  const vs=series[0]?.values||[];let at=0;const total=vs.reduce((a,v)=>a+(v||0),0);if(total<=0)return empty('구성비 산출 유보','전체 구성 및 음수 여부 확인이 필요합니다.');
  let pieces=vs.map((v,i)=>{if(v===null||v<0)return '';const angle=v/total*Math.PI*2;const a=at,b=at+angle;at=b;if(angle>=Math.PI*2-.0001)return `<circle cx="145" cy="120" r="85" fill="${colors[i%colors.length]}"><title>${esc(categories[i])}: ${num(v)}%</title></circle>`;return `<path d="M145 120 L${145+85*Math.cos(a)} ${120+85*Math.sin(a)} A85 85 0 ${angle>Math.PI?1:0} 1 ${145+85*Math.cos(b)} ${120+85*Math.sin(b)} Z" fill="${colors[i%colors.length]}"><title>${esc(categories[i])}: ${num(v)}%</title></path>`}).join('');
  return `<svg class="chart" role="img" aria-label="${esc(title)}" viewBox="0 0 620 250">${pieces}${categories.map((c,i)=>`<rect x="300" y="${45+i*24}" width="9" height="9" fill="${colors[i%colors.length]}"/><text x="320" y="${54+i*24}">${esc(c)} ${num(vs[i])}%</text>`).join('')}</svg>`;
 }
 const height=285,right=25,top=20,bottom=45;
 let min=Math.min(0,...all),max=Math.max(0,...all);if(kind==='stacked100'){min=0;max=100}if(max===min)max=min+1;if(kind==='waterfall'){let running=0;const sums=series[0].values.filter(v=>v!==null).map(v=>running+=v);min=Math.min(0,...sums);max=Math.max(1,...sums)}
 if(kind==='line' && options.tight){
  const low=Math.min(options.reference,...all),high=Math.max(options.reference,...all);
  const padding=Math.max(1,(high-low)*.08);
  min=low-padding;max=high+padding;
 }
 const lineColor=index=>options.colors?.[index]||colors[index%colors.length];
 const tickDigits=options.tight && max-min<8 ? 1 : 0;
 const ticks=chartTickLabels(min,max,tickDigits),left=chartAxisMargin(ticks,65),width=Math.max(760,left+right+280);
 const x=i=>left+i*(width-left-right)/Math.max(1,categories.length-1),y=v=>height-bottom-(v-min)/(max-min)*(height-top-bottom);
 let parts=[],hasCaution=false,references=[];for(const {value:v,label} of ticks){parts.push(`<line class="gridline" x1="${left}" y1="${y(v)}" x2="${width-right}" y2="${y(v)}"/><text class="axis-tick" data-axis="left" x="${left-9}" y="${y(v)+4}" text-anchor="end">${label}</text>`)}
 if(kind==='line'&&Number.isFinite(options.reference)&&options.reference>=min&&options.reference<=max){
  const baseline=y(options.reference);
  parts.push(`<line class="trend-reference" x1="${left}" y1="${baseline}" x2="${width-right}" y2="${baseline}"><title>기준선 ${num(options.reference)}</title></line>`);
 }
 parts.push(chartCategoryLabels(categories,x,width,height-18));
 if(kind==='stacked100'){
  const barWidth=Math.min(60,(width-left-right)/categories.length*.6);categories.forEach((c,i)=>{let sum=0;series.forEach((s,j)=>{const v=s.values[i];if(v===null||v<0)return;parts.push(`<rect x="${x(i)-barWidth/2}" y="${y(sum+v)}" width="${barWidth}" height="${Math.max(0,y(sum)-y(sum+v))}" fill="${colors[j%colors.length]}"><title>${esc(s.name)} ${esc(c)}: ${num(v)}%</title></rect>`);sum+=v})});
 }else if(kind==='bar'||kind==='waterfall'){
  let cumulative=0;if(kind==='waterfall'){let vals=series[0].values.filter(v=>v!==null);let running=0;const sums=vals.map(v=>running+=v);min=Math.min(0,...sums);max=Math.max(1,...sums)}
  series.forEach((s,j)=>s.values.forEach((v,i)=>{if(v===null)return;const base=kind==='waterfall'?cumulative:0;const end=base+v;if(kind==='waterfall')cumulative=end;const w=Math.min(45,(width-left-right)/categories.length/series.length*.7);parts.push(`<rect x="${x(i)-w/2+j*w}" y="${Math.min(y(base),y(end))}" width="${w}" height="${Math.max(1,Math.abs(y(base)-y(end)))}" fill="${kind==='waterfall'?(v>=0?'#19a18c':'#c56d74'):colors[j%colors.length]}"><title>${esc(s.name)} ${esc(categories[i])}: ${num(v)} ${esc(unit)}</title></rect>`)}));
 }else {
  const lineSeries=series.map(s=>({...s,values:s.values.map(v=>v==null||(typeof v==='string'&&!v.trim())?null:Number(v))}));
  references=chartReferenceStrokes(lineSeries,x,y);
  parts.push(...references);
  lineSeries.forEach((s,j)=>{
  const values=s.values;
  const paths=chartObservationPaths(values,x,y,s.breaks),color=lineColor(j);
  hasCaution=hasCaution||Boolean(paths.caution);
  const dots=values.map((v,i)=>Number.isFinite(v)?`<circle cx="${x(i)}" cy="${y(v)}" r="3.5" fill="${color}"><title>${esc(s.name)} ${esc(categories[i])}: ${num(v)} ${esc(unit)}</title></circle>`:'');
  parts.push(`<g class="series">${chartObservationStrokes(paths,color,2.4)}${dots.join('')}</g>`)
 });}
 return `<svg class="chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(title)}">${parts.join('')}</svg><div class="legend">${series.map((s,i)=>`<span><i class="legend-dot" style="background:${lineColor(i)}"></i>${esc(s.name)}</span>`).join('')}<span class="muted">단위 ${esc(unit)}</span>${chartCautionLegend(hasCaution)}${chartReferenceLegend(references.length>0)}</div>`;
}
function showModal(title,body,submitText,fn){if(state.companySearchOpen){cancelCatalogSearch();state.companySearchOpen=false;window.CIProgress.setForegroundBlocked?.(false)}state.pending=fn;$('#modal').innerHTML=`<h2>${esc(title)}</h2>${body}<div class="modal-actions"><button data-action="close-modal">닫기</button>${submitText?`<button class="primary" data-action="modal-submit">${esc(submitText)}</button>`:''}</div>`;$('#overlay').classList.remove('hidden')}
function closeModal(){cancelCatalogSearch();$('#overlay').classList.add('hidden');state.companySearchOpen=false;window.CIProgress.setForegroundBlocked?.(false);state.pending=null}
function rememberCompanyScope(company=state.company){const scope=$('#scope')?.value;if(company&&['CFS','OFS'].includes(scope))sessionStorage.setItem('ci-scope:'+company,scope)}
function applyCompanyScope(company=state.company){const scope=company&&sessionStorage.getItem('ci-scope:'+company);if($('#scope'))$('#scope').value=['CFS','OFS'].includes(scope)?scope:'CFS'}
function updateCompanySelect(){const selection=$('#company');if(!selection)return;selection.innerHTML='<option value="">기업을 검색해 지정하십시오</option>'+state.companies.map(c=>`<option value="${esc(c.id)}" ${c.id===state.company?'selected':''}>${esc(c.name)}${c.stock_code?' ('+esc(c.stock_code)+')':''}</option>`).join('');selection.value=state.company||'';$('#notice').className=state.demo?'notice demo':'notice hidden';$('#notice').textContent=state.demo?'가상 자료 · 실제 공시 아님':''}
// Restore the selected company rather than silently removing it when a free
// instance is replaced. Only official identity metadata comes from DART.
const restoringCompanies=new Map();
async function ensureCompanyReady(cid,isCurrent=()=>true){
 if(!cid||state.demo)return null;
 let pending=restoringCompanies.get(cid);
 if(!pending){
  pending=api('/api/companies/'+encodeURIComponent(cid)+'/restore',{});restoringCompanies.set(cid,pending);
 }
 let result;
 try{result=await pending}finally{if(restoringCompanies.get(cid)===pending)restoringCompanies.delete(cid)}
 const c=result.company;
 if(!c||!c.id)throw Error('기업 식별정보를 확인하지 못했습니다.');
 if(!isCurrent())return c;
 if(result.generation&&result.generation!==state.serverGeneration){
  if(typeof v2State!=='undefined')v2State.prepared.clear();if(typeof uiInvalidate==='function')uiInvalidate();
  state.serverGeneration=result.generation;
 }
 state.companies=[...(state.companies||[]).filter(x=>x.id!==cid&&x.id!==c.id),c].sort((a,b)=>a.name.localeCompare(b.name,'ko'));
 if(state.company===cid){
  if(c.id!==cid){const prev=sessionStorage.getItem('ci-scope:'+cid);if(prev)sessionStorage.setItem('ci-scope:'+c.id,prev);state.company=c.id}
  sessionStorage.setItem('ci-company',c.id);
  updateCompanySelect();
 }
 return c;
}
async function loadCompanies(isCurrent=()=>true){
 // The first request after a restart can itself see a new generation. A selected
 // company is recovered first; without one, clear the outdated generation.
 if(state.company&&!state.demo){
  try{await ensureCompanyReady(state.company,isCurrent)}catch(e){
   if(!isCurrent())return;
   if(e.status===401)throw e;
   state.companyRecoveryError=e.message;applyCompanyScope();updateCompanySelect();return;
  }
 }else state.serverGeneration=null;
 if(!isCurrent())return;
 const companies=await api('/api/companies?demo='+state.demo);
 if(!isCurrent())return;
 state.companies=companies;
 if(!state.companies.some(c=>c.id===state.company))state.company=state.demo?state.companies[0]?.id:'';
 applyCompanyScope();updateCompanySelect();
}
let renderId=0,renderProgressId=null;
function activityMarkup(label='요청 처리',text='확인된 응답을 기다리는 중'){
 return '<section class="engine-activity" data-progress-activity aria-label="현재 처리 작업"><div class="engine-activity-heading"><span>현재 처리 작업</span><span class="engine-signal" aria-hidden="true"></span></div><ul role="status" aria-live="polite"><li data-activity-state="running"><span class="activity-dot" aria-hidden="true"></span><div><b>'+esc(label)+'</b><span>'+esc(text)+'</span></div></li></ul></section>';
}
function loadingView(text='자료 확인 중'){
 return '<div class="argus-inline-loading" role="status"><span class="argus-eye-loader" aria-hidden="true"><span class="argus-orbit"></span><img src="/static/favicon.svg" alt=""><span class="argus-scan"></span></span><span>'+esc(text)+'</span>'+activityMarkup()+'</div>';
}
function setPageLoading(html){
 const main=$('#main');main.setAttribute('aria-busy','true');main.innerHTML=html;
}
async function render({refresh=false,recovery=0}={}){
 const token=++renderId,route=state.route,company=state.company;
 const main=$('#main'),isCurrent=()=>token===renderId;
 if(renderProgressId){window.CIProgress.end(renderProgressId);renderProgressId=null}
 let shell='',auto=false,progressId=null,deadlineTimer=null;
 const blockedByCollection=()=>!state.demo&&['starting','running'].includes(state.collection?.status)&&state.collection.company_id===company&&route!=='settings';
 try{
  if(refresh&&typeof uiInvalidate==='function')uiInvalidate();
  nav();
  const isV2=route.startsWith('v2-')&&company;
  shell=isV2?v2Shell():route==='compare'?compareShell():'';
  const collection=state.collection;
  // Manual filing jobs retain their own progress, and partial data is not
  // presented as complete while the running job is being checked.
  if(!state.demo&&collection?.status==='unverified'&&collection.company_id===company&&route!=='settings'){
   main.innerHTML=shell+panel('수집 상태 확인 실패',empty('수집 상태를 다시 확인하십시오.',collection.detail?.reason||'','<button data-action="resume-collection">다시 확인</button><button data-action="release-collection">상태 확인 종료</button>'));return;
  }
  if(blockedByCollection()){setPageLoading(shell+loadingView('공시 수집 중'));return}
  setPageLoading(shell+loadingView());
  auto=Boolean(company&&!state.demo&&(isV2||route==='notes'));
  const context=auto?v2Context():null,kinds=auto?(route==='notes'?['business']:v2PrepareKind()):[];
  const title=auto?((V2_NAMES[route]||'주석 탐색')+' 자료 확인 중'):{notes:'공시 분석 중',compare:'기업 비교 중',risk:'재무위험 분석 중'}[route]||'자료 확인 중';
  const detail=auto?[companyName(),...kinds.map(k=>V2_PREPARE_LABELS[k])].filter(Boolean).join(' · '):companyName();
  // Automatic page loads already have an inline loader. Never obscure a
  // usable company search or a completed view with a competing modal.
  const activity=new Map();
  const updateActivity=()=>{if(isCurrent()&&progressId)window.CIProgress.update?.(progressId,{activity:[...activity.values()].flat()})};
  const phase=(label,text)=>{activity.clear();activity.set('page',[{label,text,state:'running'}]);updateActivity()};
  progressId=(company||route==='compare')&&(auto||!window.CIProgress.hasJob())?window.CIProgress.begin(title,{detail,delay:250,minimized:true,activity:[{label:'기업 확인',text:company?'기업 식별 및 저장 자료 확인 중':'자료 조회 준비 중',state:'running'}]}):null;
  renderProgressId=progressId;
  if(progressId)window.CIProgress.attachInline?.(progressId,main.querySelector?.('[data-progress-activity]'));
  const work=(async()=>{
  let jobs=[];
  if(company&&!state.demo&&(auto||route==='risk')){
   const restored=await ensureCompanyReady(company,isCurrent);
   if(!isCurrent())return;
   if(restored?.id!==company)return await render({refresh,recovery});
   if(auto&&JSON.stringify(context)!==JSON.stringify(v2Context()))return await render({refresh,recovery});
  }
  if(auto){
   for(const k of kinds)activity.set(k,v2ActivityRows(k,{status:'starting'}));
   if(kinds.length)updateActivity();
   jobs=await v2AutoPrepare(refresh,context,kinds,(kind,rows)=>{
    if(!isCurrent()||!progressId)return;
    activity.set(kind,rows);updateActivity();
   });
   if(!isCurrent())return;
   // Filters may change while a minimized job is running. Only show the
   // snapshot we collected, or begin preparation for the newly selected context.
   if(JSON.stringify(context)!==JSON.stringify(v2Context()))return await render();
   // Once per company, switch only when the original filing explicitly has no
   // consolidated statement and a separate statement exists. The visible scope
   // selector changes with the data; the user can still select either scope.
   const periods=jobs.flatMap(j=>j.detail?.results||[]).filter(r=>r.year===context.year&&r.quarter===(context.period==='annual'?4:context.quarter));
   if(context.scope==='CFS'&&!scopeFallbackCompanies.has(company)&&periods.some(r=>r.status==='scope_mismatch'&&r.available_scope==='OFS')&&!periods.some(r=>['collected','reused'].includes(r.status))){
    scopeFallbackCompanies.add(company);$('#scope').value='OFS';rememberCompanyScope(company);toast('연결재무제표 미공시 · 별도재무제표로 조회합니다.');return await render();
   }
  }
  if(activity.size){activity.set('page',[{label:'분석 결과',text:'결과 데이터 조회·화면 구성 중',state:'running'}]);updateActivity()}
  else phase('분석 결과','결과 데이터 조회·화면 구성 중');
  let html;
  if(!company&&!['settings','compare'].includes(route))html=await companyLanding();
  else switch(route){
   case 'v2-summary':case 'v2-business':case 'v2-people':case 'v2-patents':case 'v2-disclosures':case 'v2-finance':case 'v2-fundamental':case 'v2-valuation':case 'v2-debt':
    html=await v2Page(auto?v2PreparationStatus(jobs):'');break;
   case 'reports':html=state.report?await reportEditor():await reportHome();break;
   case 'dashboard':html=await dashboard();break;
   case 'company':html=await companyPage();break;
   case 'notes':html=await filingPage(auto?v2PreparationStatus(jobs):'');break;
   case 'workforce':case 'technology':case 'quality':case 'trends':case 'relations':html=await recordsPage();break;
   case 'risk':html=await riskPage();break;
   case 'compare':html=await comparePage(refresh,isCurrent);break;
   case 'research':html=await researchPage();break;
   case 'settings':html=await settingsPage();break;
  }
  if(isCurrent()){
   if(auto&&JSON.stringify(context)!==JSON.stringify(v2Context()))return await render();
   // A manual job may have started during the request.
   if(!state.demo&&['starting','running'].includes(state.collection?.status)&&state.collection.company_id===company&&route!=='settings'){
    setPageLoading(shell+loadingView('공시 수집 중'));return;
   }
   main.innerHTML=html;if(progressId){window.CIProgress.end(progressId);if(renderProgressId===progressId)renderProgressId=null;progressId=null}main.setAttribute('aria-busy','false');if(typeof uiEvidenceSetup==='function')uiEvidenceSetup(main);
   if(typeof deepHydrate==='function')deepHydrate(main,token);
   if(typeof deepAutoSources==='function')deepAutoSources(main,token);
  }
  })();
  // This limits the visible page wait, not the server-side collection itself.
  // A later retry can reconnect to the original job without duplicate collection.
  await (typeof setTimeout==='function'?Promise.race([work,new Promise((_,reject)=>{
   deadlineTimer=setTimeout(()=>{const e=Error('화면 대기 시간이 초과되었습니다. 수집 작업은 서버에서 계속될 수 있습니다. 다시 확인해 주세요.');e.code='render_timeout';reject(e)},8*60*1000);
  })]):work);
 }catch(e){
  if(isCurrent()&&company&&!state.demo&&recovery<1&&['server_changed','company_not_found'].includes(e.code)){
   return await render({refresh:false,recovery:recovery+1});
  }
  if(isCurrent()){
   // Invalidate the token before publishing the timeout screen: an eventual
   // late response must not overwrite the visible retry panel or next company.
   if(e.code==='render_timeout')++renderId;
   main.innerHTML=shell+panel('자료 확인 실패',empty('요청을 완료하지 못했습니다.',e.message,'<button '+(auto?'data-v2="retry"':'data-action="reload"')+'>다시 확인</button>'));
   main.setAttribute('aria-busy','false');
  }
 }finally{
  if(deadlineTimer!==null&&typeof clearTimeout==='function')clearTimeout(deadlineTimer);
  if(progressId)window.CIProgress.end(progressId);
  if(renderProgressId===progressId)renderProgressId=null;
  if(isCurrent()&&!blockedByCollection())main.setAttribute('aria-busy','false');
 }
}

function reportSectionOptions(){
 const template=state.reportTemplates?.find(t=>String(t.id)===$('#report-template')?.value);
 const choices=template?.sections?.map(entry=>[entry.key,entry.title])||sections;
 return choices.map(([key,title])=>`<label class="section-option"><input type="checkbox" class="report-section" value="${esc(key)}" checked>${esc(title)}</label>`).join('');
}
function reportSectionCount(){
 const count=$$('.report-section');
 $('#section-count').textContent=count.filter(input=>input.checked).length+'/'+count.length+'개 항목';
}
async function reportHome(){
 const view=uiViews.reports,tabs=uiTabs('reports',[['create','새 보고서'],['library','저장된 보고서']],view);
 const head=heading('기업조사 보고서',companyName()+' · '+(ctx().scope==='CFS'?'연결':'별도')+' · 공개 기준일 '+ctx().as_of,'<button data-action="template">Word 양식 등록</button>')+tabs;
 if(view==='library')return head+uiReportLibrary(await api('/api/reports?demo='+state.demo));
 const templates=await api('/api/templates');
 state.reportTemplates=templates;
 const options=templates.map(t=>`<option value="${t.id}">${esc(t.name)}</option>`).join('');
 const peers=state.companies.filter(c=>c.id!==state.company);
 const years=ctx().year;
 return head+
  panel('새 보고서',`<div class="panel-body">
   <div class="report-form"><label>시작 연도<input type="number" id="report-start" value="${filingStartYear(years)}" min="2015" max="2100"></label>
   <label>종료 연도<input type="number" id="report-end" value="${years}" min="2015" max="2100"></label>
   <label>보고서 양식<select id="report-template">${options}<option value="">ARGUS 기본</option></select></label></div>
   <div class="toolbar"><h3>보고서 항목</h3><span id="section-count" class="pill blue">${(templates[0]?.sections||sections).length}개 항목</span>
   <button class="quiet" data-action="select-sections">전체 선택</button></div>
   <div id="report-section-options" class="report-checklist">${(templates[0]?.sections||sections.map(([key,title])=>({key,title}))).map(item=>
    `<label class="section-option"><input type="checkbox" class="report-section" value="${esc(item.key)}" checked>${esc(item.title)}</label>`).join('')}</div>
   <details class="report-peers"><summary>비교 기업 선택</summary><div id="report-peers" class="report-checklist">
    ${peers.map(c=>`<label class="section-option"><input type="checkbox" name="report-peer" value="${esc(c.id)}">${esc(c.name)}</label>`).join('')||'<p class="small">비교할 기업을 먼저 검색해 등록하십시오.</p>'}
   </div><p class="small muted">비교에는 선택한 기업의 저장된 동일 기간·범위 공시를 사용합니다.</p></details>
   <label class="report-inline-check"><input id="report-auto-evidence" type="checkbox" checked>공시 분석표·차트와 핵심 주석 자동 삽입</label>
   <div class="toolbar"><button class="primary" data-action="create-report">저장된 자료로 초안 작성</button>
   ${state.demo?'':'<button data-action="collect-create-report">공시 수집 후 초안 작성</button>'}</div></div>`);
}

function blockHTML(b,si,bi){let body='';if(b.type==='paragraph')body=`<div contenteditable="true" data-edit="paragraph" data-si="${si}" data-bi="${bi}">${esc(b.text)}</div>`;if(b.type==='table')body=`<div class="table-wrap"><table><thead><tr>${b.headers.map((h,ci)=>`<th contenteditable="true" data-edit="header" data-si="${si}" data-bi="${bi}" data-ci="${ci}">${esc(h)}</th>`).join('')}</tr></thead><tbody>${b.rows.map((r,ri)=>`<tr>${b.headers.map((h,ci)=>`<td contenteditable="true" data-edit="cell" data-si="${si}" data-bi="${bi}" data-ri="${ri}" data-ci="${ci}">${esc(r[ci]??'')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;if(b.type==='chart')body=`<h3>${esc(b.title)}</h3>`+chart(b.categories,b.series,b.title,'',b.chart_kind||'line');if(b.title||b.description||b.evidence_cells?.length)body=`${b.type==='table'&&b.title?`<h3>${esc(b.title)}</h3>`:''}${b.description||b.evidence_as_of?`<p class="small muted">${esc([b.description,b.evidence_as_of?'공개 기준일 '+b.evidence_as_of:''].filter(Boolean).join(' · '))}</p>`:''}${body}${b.evidence_cells?.length?reportCells(b.evidence_cells):''}`;return `<div class="editor-block"><div class="block-meta">${badge(({fact:'확인된 사실',calculated:'산출',estimate:'추정',interpretation:'분석 해석',implication:'경영 시사점',user_edit:'사용자 편집',extracted:'추출 / 원문 검토 전'})[b.classification]||'분석',b.classification==='estimate'?'amber':'')}${(b.source_ids||[]).map(sourceBtn).join('')}<span class="block-actions">${b.type==='chart'?`<button data-chart-edit="${si}:${bi}">차트 데이터 편집</button>`:''}<button data-remove-block="${si}:${bi}">삭제</button></span></div>${body}</div>`}
function reviewBadge(section){
 if(section.refresh_proposal)return badge('재분석 후보','amber');
 return section.reviewed_at?badge('검토 완료','green'):badge('검토 전');
}
function reportSectionView(section,index){
 const proposal=section.refresh_proposal;
 const hasNew=proposal?.blocks.some(b=>b.filing_key&&!section.blocks.some(x=>x.filing_key===b.filing_key));
 const command=(action,label)=>`<button data-section-command="${esc(section.key)}:${action}">${label}</button>`;
 return `<section class="editor-section" id="report-${esc(section.key)}">
  <div class="report-section-heading"><div><h2>${esc(section.title)}</h2>
   <div class="chip-row">${reviewBadge(section)}${section.edited?badge('직접 편집','blue'):''}
   ${section.generated_as_of?`<span class="small muted">공개 기준 ${esc(section.generated_as_of)}</span>`:''}</div></div>
   <div class="heading-actions"><button data-refresh-section="${esc(section.key)}">항목 재분석</button>
    <button data-add-paragraph="${index}">문단 추가</button>
    ${proposal?'':section.reviewed_at?command('reopen','검토 다시 열기'):command('review','검토 완료')}</div>
  </div>
  ${proposal?`<div class="proposal"><b>재분석 후보</b><div class="toolbar">
    <button data-view-proposal="${index}">현재 내용과 비교</button>
    ${hasNew?command('append','새 표·차트 추가'):''}${command('replace','내용 교체')}${command('keep','기존 내용 유지')}
   </div></div>`:''}
  ${section.blocks.map((b,bi)=>blockHTML(b,index,bi)).join('')}
  ${section.missing?.length?`<div class="gaps"><b>추가 확인</b><ul>${section.missing.map(m=>`<li>${esc(m)}</li>`).join('')}</ul></div>`:''}
 </section>`;
}
async function reportEditor(){
 const r=state.report;
 const versions=await api(`/api/reports/${r.report_id}/versions`);
 const reviewed=r.sections.filter(s=>s.reviewed_at&&!s.refresh_proposal).length;
 const gaps=r.sections.flatMap(s=>(s.missing||[]).map(text=>({section:s,text})));
 return heading(r.title,`${r.context.start_year}~${r.context.end_year}년 · ${r.context.scope==='CFS'?'연결':'별도'} · 보고서 기준일 ${r.context.as_of}`,
  '<button data-action="report-home">보고서 목록</button>')+
  `<div class="editor-toolbar">
   <div class="toolbar"><b>v${r.version}</b>${badge('검토 '+reviewed+'/'+r.sections.length,reviewed===r.sections.length?'green':'blue')}
   <span id="dirty" class="small muted">${state.dirty?'저장하지 않은 편집 내용':'저장됨'}</span></div>
   <div class="heading-actions"><button data-action="save-report">편집 저장</button>
    <button data-action="diff-report" ${versions.length<2?'disabled':''}>버전 비교</button>
    <label class="export-select"><span>출력 형식</span><select id="export-format"><option value="docx">Word</option><option value="pptx">PowerPoint</option>
    <option value="brief">경영진 요약 PPT</option><option value="xlsx">Excel</option><option value="pdf">PDF</option></select></label>
    <button class="primary" data-action="export-report">내보내기</button></div>
  </div>
  <div class="report-layout"><article class="editor-paper">${r.sections.map(reportSectionView).join('')}</article>
  <aside class="report-sidebar">${panel('보고서 항목',`<div class="panel-body"><ul class="report-side-list">${r.sections.map(s=>
   `<li><a href="#report-${esc(s.key)}">${esc(s.title)}</a>${reviewBadge(s)}</li>`).join('')}</ul></div>`)}
   ${panel('공시 수집·재분석',`<div class="panel-body">
    <label>새 공개 기준일<input id="report-review-date" type="date" value="${esc(ctx().as_of||r.context.as_of)}"></label>
    <div class="report-sidebar-actions"><button data-action="refresh-report">저장된 근거로 재분석</button>
    ${state.demo?'':'<button data-action="collect-refresh-report">공시 수집 후 재분석</button>'}
    <button data-action="insert-filing-blocks">공시 분석표·차트 추가</button><button data-action="add-note-to-report">검토한 주석 추가</button></div></div>`)}
   ${gaps.length?panel('추가 확인 '+gaps.length+'건',`<ul class="report-gap-list">${gaps.map(({section,text})=>
    `<li><a href="#report-${esc(section.key)}">${esc(section.title)}</a><span>${esc(text)}</span></li>`).join('')}</ul>`):''}
   ${panel('버전 이력',table(['버전','변경 내용'],versions.slice(-8).reverse().map(v=>['v'+v.version,v.reason])))}
  </aside></div>`;
}

async function dashboard(){const [f,r,docs,list]=await Promise.all([api(`/api/financials/${state.company}?${qs()}`),api(`/api/risk/${state.company}?${qs()}`),api(`/api/documents?company_id=${state.company}&${qs()}`),api('/api/alerts?demo='+state.demo)]);return heading('종합 대시보드',companyName()+'의 실적, 위험 변화, 최근 근거를 함께 확인합니다.','<button class="primary" data-route="reports">보고서 작성</button>')+`<div class="kpis">${[['revenue','매출액'],['operating_profit','영업이익'],['cfo','영업현금흐름']].map(([k,t])=>`<div class="kpi"><div class="label">${t}</div><div class="value">${metric(f.values[k],k)}</div><div class="meta">${f.year}년 · 억원 · ${f.scope}</div></div>`).join('')}<div class="kpi"><div class="label">재무위험</div><div class="value">${r.headline?.kind==='event'?badge(r.headline.label,'red'):gradeBadge(r.headline?.label||r.grade)}</div><div class="meta">평가 가능 범위 ${r.coverage}%</div></div></div><div class="grid2">${panel('실적 추이',`<div class="panel-body">${chart(f.series.map(x=>x.label),['revenue','operating_profit'].map(k=>({name:f.labels[k],values:f.series.map(x=>x.values[k]===null?null:x.values[k]/1e8)})))}<div class="statusline">공개 기준 ${esc(f.as_of)} / ${f.source_ids.map(sourceBtn).join(' ')}</div></div>`)}${panel('주요 위험신호',r.signals.length?r.signals.map(s=>`<div class="rule-card"><i class="stripe"></i><div><h3>${esc(s.title)}</h3><p>${esc(s.criterion)}</p></div>${badge('탐지','amber')}</div>`).join(''):empty(r.grade==='평가 유보'?'재무위험 평가 유보':'현재 규칙에서 탐지 신호 없음',r.grade==='평가 유보'?'공식 재무·만기·감사 근거가 부족합니다.':'누락된 위험요인과 미래 사건의 부재를 의미하지 않습니다.'))}</div>`+panel('최근 수집 근거',sourceTable(docs.slice(-6).reverse()))+panel('위험 변경 이력',table(['기업','변경일','이전','현재','근거'],list.slice(0,5).map(a=>[esc(a.name),esc(a.created_at.slice(0,10)),esc(a.previous_grade||'최초'),gradeBadge(a.grade),esc(a.reason)]),true))}
function sourceTable(docs){return table(['자료명','수집 경로','자료 유형','기준일','공개일','범위','원문'],docs.map(d=>[esc(d.title),esc(d.provider),badge(d.source_type,d.source_type==='언론 보도'?'amber':''),esc(d.reference_date),esc(d.published_at.slice(0,10)),esc(d.scope),sourceBtn(d.id)]),true)}
async function companyPage(){const f=await api(`/api/financials/${state.company}?${qs()}`);return heading('기업분석',companyName()+' · 금액은 억원, 비율과 배수는 지표별로 표시합니다.','<button data-action="import">확인 자료 등록</button><button data-action="financial-csv">CSV 내보내기</button>')+`<div class="kpis">${[['revenue','매출액'],['operating_margin','영업이익률'],['fcf','FCF'],['debt_ratio','부채비율']].map(([k,t])=>`<div class="kpi"><div class="label">${t}</div><div class="value">${metric(f.values[k],k)}</div><div class="meta">${k.includes('margin')||k.includes('ratio')?'비율':'억원'} / ${f.period}</div></div>`).join('')}</div>`+panel('재무지표 추이',`<div class="panel-body">${chart(f.series.map(x=>x.label),['revenue','operating_profit','cfo'].map(k=>({name:f.labels[k],values:f.series.map(x=>x.values[k]===null?null:x.values[k]/1e8)})))}</div>`)+panel('지표 및 산식',table(['지표','현재 값',...f.series.slice(0,-1).map(s=>s.label),'산식'],Object.entries(f.labels).map(([k,label])=>[`<button class="textlink" data-metric="${esc(k)}">${esc(label)}</button>`,`<div class="num">${metric(f.values[k],k)}</div>`,...f.series.slice(0,-1).map(s=>`<div class="num">${metric(s.values[k],k)}</div>`),`<span class="small muted">${esc(f.formulas[k]||'원문 확인 관측값')}</span>`]),true))+panel('정합성 및 출처',`<div class="panel-body"><p class="small">지표 확보율 ${f.coverage}% / ${f.checks.length?f.checks.map(esc).join('<br>'):'확인 가능한 재무 항등식 검사에서 불일치가 보고되지 않았습니다.'}</p>${f.source_ids.map(sourceBtn).join(' ')}</div>`)}
async function notesPage(){const d=await api(`/api/notes/${state.company}?${qs()}`);state.notes=d;let active=d.datasets.find(x=>x.id===state.activeDataset)||d.datasets[0];state.activeDataset=active?.id;return heading('재무제표 주석 심층분석',companyName(),'<button data-action="collect-notes">기간별 원문 수집</button><button data-action="import-note">주석 원문 등록</button>')+`<div class="report-intro">원문 탐색 후보 · 검증된 수치 별도 표시</div><div class="grid2">${panel('중요 주석 및 특이사항',d.screening.length?table(['주석','분류','탐색 단서','확인'],[...d.screening].sort((a,b)=>Number(/유동성|금융위험|만기|사채|차입금|기한이익/.test(b.title))-Number(/유동성|금융위험|만기|사채|차입금|기한이익/.test(a.title))).slice(0,15).map(n=>[esc(n.title),esc(n.topic_labels.join(', ')),esc(n.risk_keywords.join(', ')||'수치·구조 확인'),`<button class="textlink" data-note="${n.note_id}">표·원문 검토</button>`]),true):empty('수집된 주석이 없습니다.','공식 공시 원문을 수집하거나 보유한 HTML·XML을 등록하십시오.'))}${panel('교차분석',d.cross_analysis.length?`<div class="panel-body">${d.cross_analysis.map(x=>`<h3>${esc(x.title)}</h3><p class="small">${esc(x.fact)}</p><p class="small muted">${esc(x.interpretation)} ${esc(x.followup)}</p>`).join('')}</div>`:empty('교차 검토를 위한 자료 확보 필요','관련 주석 및 재무 본문이 함께 확보되면 검토 단서를 표시합니다.'))}</div>`+(d.auto_candidates?.length?panel('자동 추출한 정량분석 후보',table(['주석','기간','단위','검토 상태','작업'],d.auto_candidates.map((c,i)=>[esc(c.data.title),esc(c.data.periods.join(', ')),esc(c.data.unit),badge('집계 기준 확인 전','amber'),`<button class="textlink" data-auto-candidate="${i}">분석·검토</button>`]),true)):'')+panel('검토한 주석 데이터셋',d.datasets.length?`<div class="panel-body"><div class="toolbar"><select id="dataset-select">${d.datasets.map(ds=>`<option value="${ds.id}" ${ds.id===active?.id?'selected':''}>${esc(ds.data.title)}</option>`).join('')}</select><button data-action="edit-dataset">집계 기준·수치 검토</button><button data-action="note-peer-compare">동일 기준 주석 비교</button><button data-action="add-note-to-report">보고서에 삽입</button></div>${active?datasetHTML(active):''}</div>`:empty('검토 완료된 표가 없습니다.','추출한 표에서 기간·단위·총계·범위를 확인해 정량분석에 사용할 수 있습니다.'))+panel('주석 목차 및 원문 검색',`<div class="panel-body"><div class="toolbar"><input id="note-search" class="search-field" placeholder="주석 제목, 본문, 표 검색"><button data-action="search-notes">검색</button></div><div id="note-results">${table(['주석','표준 분류','원문 위치','작업'],d.notes.map(n=>[esc(n.title),esc(n.standard_key),`<span class="mono">${esc(n.locator)}</span>`,`<button class="textlink" data-note="${n.id}">확인</button>`]),true)}</div></div>`)}
function datasetHTML(ds){const a=ds.analysis,d=ds.data;return `<div class="chip-row">${badge(d.unit)}${badge(d.scope)}${badge(d.definition)}${badge(a.comparable?'동일 분류':'분류 변경',a.comparable?'green':'amber')}${sourceBtn(d.document_id)}</div>${table(['항목',...a.periods,'CAGR'],a.rows.map(r=>[r.label,...r.values.map(v=>num(v)),r.cagr===null?'산출 유보':num(r.cagr)+'%']))}<div class="divider"></div><div class="analysis-grid">${a.charts.map(c=>`<div><h3>${esc(c.title)}</h3>${chart(c.categories,c.series,c.title,c.kind==='stacked100'||c.kind==='pie'?'%':c.kind==='heatmap'?'%p':d.unit,c.kind)}</div>`).join('')}</div><div class="divider"></div><h3>합계 및 구성비 검증</h3>${table(['기간','세부 합계','공시 총계','차이','결과'],a.checks.map(c=>[c.period,num(c.sum),num(c.total),num(c.difference),c.status]))}${a.anomalies.length?`<h3 style="margin-top:20px">주요 변화</h3>${table(['항목','시점','증감','증감률','구성비'],a.anomalies.map(x=>[x.label,x.period,num(x.change),num(x.rate)+'%',num(x.share)+'%']))}`:''}<p class="section-caption">${esc(a.cagr_note)} / ${esc(d.table_locator)} / 기준 기간 ${esc(a.periods.at(-1))}</p>`}
const recordConfig={workforce:['인력·조직 분석','workforce','직군별 인원과 집계 범위를 구분합니다.'],technology:['기술·연구개발 분석',null,'연구개발 근거와 특허의 상태·패밀리를 함께 확인합니다.'],quality:['품질·분석 경쟁력','quality','분석 대상과 조건이 일치하는 항목만 비교합니다.'],trends:['주요 사업동향','event','계획, 집행, 준공, 가동 개시를 구분해 기록합니다.'],relations:['재원산업 경영 시사점','relation','확인된 거래관계와 잠재적 제품 연관성을 구분합니다.']};
async function recordsPage(){const [title,cat,desc]=recordConfig[state.route];let all=await api(`/api/records/${state.company}?${qs()}`);let data=all.filter(r=>cat?r.category===cat:['technology','patent'].includes(r.category));let body='';if(state.route==='workforce')body=table(['직군','인원','집계범위','기준일','상태','근거'],data.map(r=>[esc(r.payload.role||r.record_key),num(r.payload.count,0),esc(r.payload.population||'미확인'),esc(r.payload.as_of||r.reference_date),badge(r.state),sourceBtn(r.document_id)]),true);else if(state.route==='technology'){const patents=data.filter(r=>r.category==='patent');const families=new Set(patents.map(r=>r.payload.family_id||'application:'+r.payload.application_id||r.record_key));body=`<div class="panel-body"><div class="chip-row">${badge('등록 근거 '+data.length)}${badge('특허 패밀리 '+families.size)}</div><p class="small muted">출원·등록·소멸·만료를 구분합니다. 최근 출원 공개 시차와 출원인·계열사 범위를 확인하십시오.</p></div>`+table(['유형','기술·특허명','IPC/CPC','법적상태','패밀리','근거'],data.map(r=>[esc(r.category),esc(r.payload.title||r.record_key),esc(r.payload.ipc||r.payload.cpc||'미확인'),esc(r.payload.legal_status||'미확인'),esc(r.payload.family_id||'미확인'),sourceBtn(r.document_id)]),true)}else if(state.route==='quality')body=table(['항목','장비/방법','대상/매질','지표/수치','비교 조건','근거'],data.map(r=>[esc(r.record_key),esc(r.payload.equipment||r.payload.method||'미확인'),esc((r.payload.analyte||'미확인')+' / '+(r.payload.matrix||'미확인')),esc((r.payload.metric_type||'')+' '+num(r.payload.value)+' '+(r.payload.unit||'')),badge(r.payload.analyte&&r.payload.method&&r.payload.matrix&&r.payload.unit?'조건 명시':'비교 유보'),sourceBtn(r.document_id)]),true);else if(state.route==='trends')body=table(['발생일','공표일','사건','진행상태','자료유형','근거'],data.map(r=>[esc(r.payload.occurred_at||'미확인'),esc(r.published_at.slice(0,10)),esc(r.payload.title||r.record_key),badge(r.payload.stage||'미확인'),badge(r.source_type,r.source_type==='언론 보도'?'amber':''),sourceBtn(r.document_id)]),true);else body=data.map(r=>`<div class="panel-body"><div class="chip-row">${badge(r.payload.relation_type||'미확인')}${badge(r.payload.confirmed?'관계 확인':'잠재적 연관성',r.payload.confirmed?'green':'amber')}${sourceBtn(r.document_id)}</div><h3>${esc(r.payload.product||'제품 미확인')}</h3><p>확인된 사실: ${esc(r.payload.fact||'미확인')}</p><p>예상 영향·검토사항: ${esc(r.payload.action||'추가 근거 확인 필요')}</p></div>`).join('');return heading(title,companyName()+' · '+desc,`<button data-record-add="${cat||'technology'}">공식 근거 등록</button>`)+panel('확인된 자료',data.length?body:empty('확인된 '+title+' 자료가 없습니다.','공식 공시·IR·인증자료 등의 근거를 등록하십시오. 미공개 인력이나 장비 수량을 임의로 추정하지 않습니다.'))+(state.route==='relations'?panel('재원산업 사업 프로필',`<div class="panel-body"><p class="small muted">공개자료 기반의 제품·공정·거점·연구개발·분석 역량과 사용자 메모를 구분해 관리합니다.</p><button data-action="profile">프로필 편집</button></div>`):'')}
async function riskPage(){
 const c=ctx();
 const view=uiViews.risk;
 const [r,log]=await Promise.all([uiRead(`/api/risk/${state.company}?${qs()}`),
  view==='history'?api('/api/alerts?'+new URLSearchParams({demo:state.demo,company_id:state.company,scope:c.scope})):Promise.resolve([])]);
 state.risk=r;
 const source=signal=>signal.evidence?.length
  ?`<button class="textlink" data-risk-evidence="${esc(signal.code)}">공시 근거</button>`
  :signal.source_ids.map(sourceBtn).join(' ');
 const triggered=[...r.signals].sort((a,b)=>b.severity-a.severity);
 const event=r.event_state;
 const checked=r.rules.filter(rule=>rule.evaluable).length;
 const headline=r.headline;
 const notice=headline&&headline.kind!=='grade'?`<section class="risk-priority" aria-label="우선 확인할 위험">
  <strong>${esc(headline.label)}</strong>
  ${event?.occurred_at?`<span>발생일 ${esc(event.occurred_at)}</span>`:''}
  ${headline.document_id?sourceBtn(headline.document_id):''}
  ${event?.debt_rows?.length?`<dl class="credit-debt-details">${event.debt_rows.map(([label,value])=>`<div${label==='공시 사유'?' class="credit-cause"':''}><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>`:''}
 </section>`:'';
 const summary=`<div class="risk-summary">
  <article><h2>확인된 신용사건</h2><div class="risk-value">${event?badge(event.title||'사건 공시','red'):'확인 자료 없음'}</div>
   <p>${event?.occurred_at?`발생일 ${esc(event.occurred_at)}`:event?'발생일 원문 확인 필요':'공시 갱신에서 최신 사건을 확인할 수 있습니다.'}</p>
   ${event?.document_id?sourceBtn(event.document_id):''}</article>
  <article><h2>통합 위험등급</h2><div class="risk-value">${debtGrade(r.integrated_grade||r.grade)}</div>
   <p>${r.grade==='평가 유보'?'필수 재무지표 확보 범위가 부족합니다.':`재무지표 점수 ${num(r.score,1)}점 · ${esc(r.grade)}`}</p></article>
  <article><h2>감지된 위험신호</h2><div class="risk-value">${triggered.length}건 ${r.urgent_codes.length?badge('긴급 검토 '+r.urgent_codes.length+'건','red'):''}</div>
   <p>${r.rules.length}개 규칙 중 ${checked}개 판정 가능</p></article>
 </div>`;
 const signals=triggered.length?`<div class="risk-signal-list">${triggered.map(signal=>`<article>
  <div><h3>${esc(signal.title)}</h3><p>${esc(riskObservation(signal))}</p></div>
  <div class="risk-signal-source">${signal.level?gradeBadge(signal.level):r.urgent_codes.includes(signal.code)?badge('긴급 검토','red'):badge('탐지','amber')}${source(signal)}</div>
 </article>`).join('')}</div>`:empty(checked?'선택 조건에서 탐지된 신호가 없습니다.':'위험을 평가할 자료가 부족합니다.',
  checked?'아래에서 확인 가능한 지표와 자료 부족 항목을 확인하십시오.':'공시를 갱신하거나 연결·별도 범위를 확인하십시오.');
 const scope=c.scope==='CFS'?'연결':'별도';
 const actions=`<button data-action="risk-history">과거 시점 분석</button>
  ${state.demo?'<button class="primary" data-action="monitor">경보 기록</button>':
  '<button class="primary" data-action="risk-refresh">최신 공시 분석</button>'}`;
 const dateLabel=`${companyName()} · ${c.year}년 ${c.quarter===4?'연간':c.quarter+'분기'} · ${scope} · 공개 기준일 ${c.as_of}`;
 const status=state.creditSync?.company_id===state.company&&state.creditSync.as_of===c.as_of?state.creditSync:null;
 const syncNote=status?`<p class="risk-sync-note">${esc(status.as_of)} 기준 신용사건 공시 확인
  ${status.gaps.length?' · '+esc(status.gaps.join(' · ')):''}</p>`:'';
 const timeline=r.credit_timeline.length?panel('신용사건 공시','<div class="panel-body ui-timeline">'+r.credit_timeline.map(event=>'<article><time>'+esc(event.published_on||'—')+'</time><div><h3>'+esc(event.title)+'</h3><small>발생일 '+esc(event.occurred_at||'미확인')+'</small>'+((event.debt_rows||[]).length?'<dl class="credit-debt-details">'+event.debt_rows.map(([label,value])=>'<div><dt>'+esc(label)+'</dt><dd>'+esc(value)+'</dd></div>').join('')+'</dl>':'')+(event.document_id?sourceBtn(event.document_id):'')+'</div></article>').join('')+'</div>'):empty('확인된 신용사건 공시 없음','');

 const base=heading('재무위험',dateLabel,actions)+uiTabs('risk',[['overview','위험 개요'],['rules','판정 지표'],['history','사건·경보 이력'],['stress','스트레스·검증']],view)+syncNote;
 if(view==='overview')return base+notice+summary+(typeof deepPanel==='function'?deepPanel(r.deep_analysis,['risk'],true):'')+(r.debt_intelligence?debtRiskSummary(r.debt_intelligence):'')+panel('발견된 위험신호',signals);
 if(view==='rules')return base+summary+panel('전체 판단 근거 · 재무지표 확보율 '+r.coverage+'%','<div class="panel-body">'+uiSearchList('risk-rules','위험신호 · 판정 기준 검색',r.rules.map(rule=>({...rule,search:[rule.title,rule.criterion,rule.level,!rule.evaluable?'자료 부족':rule.triggered?'탐지':'미탐지'].join(' ')})),rule=>'<article class="ui-rule-card"><div><h3>'+esc(rule.title)+'</h3>'+ (rule.level?gradeBadge(rule.level):badge(!rule.evaluable?'자료 부족':rule.triggered?'탐지':'미탐지',rule.triggered?'amber':''))+'</div><dl><dt>판단 기준</dt><dd>'+esc(rule.criterion)+'</dd><dt>관측값</dt><dd>'+esc(riskObservation(rule))+'</dd></dl>'+source(rule)+'</article>')+'</div>');

 if(view==='history')return base+notice+timeline+riskAlertPanel(log,r.note_coverage);
 return base+riskStressPanel()+panel('과거 탐지 성능',`<div class="panel-body"><p class="small">공식 사건 이전 시점에 공개된 자료만 사용합니다. 종합등급과 주석 위험신호의 탐지 성능을 각각 집계합니다.</p><button data-action="backtest">검증 표본 평가</button></div>`);
}

function riskStressPanel(){
 return panel('유동성 스트레스 테스트',`<div class="panel-body"><p class="small muted">TTM 현금흐름과 공시된 누적 만기 구간에 사용자 가정을 적용합니다. 미공시 만기를 월별로 배분하지 않습니다.</p><div class="form-row"><label>매출 감소 (%)<input id="stress-sales" type="number" value="10" min="0" max="100"></label><label>마진 하락 (%p)<input id="stress-margin" type="number" value="2" min="0" max="100"></label><label>매출채권 회수 지연 (일)<input id="stress-dso" type="number" value="15" min="0" max="365"></label><label>차환 가능 비율 (%)<input id="stress-refinance" type="number" value="50" min="0" max="100"></label></div><div class="form-row form-line"><button data-stress="optimistic">낙관 가정</button><button data-stress="base">기본 가정</button><button data-stress="pessimistic">비관 가정</button><button class="primary" data-action="stress">가정 적용</button><button data-action="stress-advanced">전체 가정 조정</button></div><div id="stress-results"></div></div>`);
}

function comparisonTrend(all,key) {
 const periods=all[0]?.data.series||[];
 const unit=percentKeys.has(key)?'%':key==='dio'?'일':'억원';
 const lines=all.map(({company,data})=>{
  const values=new Map(data.series.map(period=>[period.label,period.values[key]]));
  return {name:company.name,values:periods.map(period=>{
   const value=values.get(period.label);
   return value==null?null:value/(unit==='억원'?1e8:1);
  })};
 });
 return chart(periods.map(period=>period.label),lines,(periods[0]?.labels[key]||key)+' 기업 비교',unit);
}
async function researchPage(){const docs=await api(`/api/documents?company_id=${state.company}&${qs()}`);return heading('AI 심층 리서치','질문별 근거와 부족한 자료를 확인하고 보고서 항목을 갱신합니다.')+panel('조사 질문',`<div class="panel-body"><label>질문<textarea id="research-question" style="min-height:110px" placeholder="연구개발 인력, 차입금 만기, 지역별 매출 등 조사할 내용을 입력하십시오."></textarea></label><div class="form-line"><button class="primary" data-action="research">근거 및 조사 필요사항 찾기</button></div><div id="research-results"></div><div class="report-intro" style="margin-top:18px;margin-bottom:0">현재 외부 AI 모델과 자동 웹 조사는 연결되어 있지 않습니다. 저장된 원문을 검색하고 항목별 데이터 공백을 찾아줍니다.</div></div>`)+panel('조사 근거',sourceTable(docs.slice(-10).reverse()))}
async function settingsPage(){
 const view=uiViews.settings,head=heading('설정','','<button data-action="company-add">기업 검색·등록</button>')+uiTabs('settings',[['collection','자료 수집'],['documents','자료·출처 관리'],['publicSources','공공데이터 출처'],['patents','기술 분류'],['jobs','수집 이력'],['validation','공시 검증'],['risk','위험 모델'],['display','화면 설정'],['backup','백업·복원']],view);
 if(view==='documents'){const scope=state.company?uiViews.documentsScope:'all';return head+uiTabs('documentsScope',[['company','현재 기업'],['all','전체 기업']],scope)+uiDocumentLibrary(await api('/api/documents?'+qs(scope==='company'?{company_id:state.company}:{})))}
 if(view==='patents')return head+await patentSettingsPanel();
 if(view==='publicSources'){
  const context=ctx(),query=new URLSearchParams({year:context.year,demo:state.demo,...(state.company?{company_id:state.company}:{})});
  const sources=await api('/api/v2/public-data/status?'+query);
  const patent=await api('/api/v2/patents/config?'+new URLSearchParams({demo:state.demo,...(state.company?{company_id:state.company}:{})}));
  sources.push({name:'KIPRIS Plus 특허 공개·등록공보',configured:patent.configured,source_url:patent.source_url});
  return head+panel('공공데이터 연동',table(['기관','키 등록','현재 기업 수집 시각','참조 기준','확인 사항','출처'],sources.map(s=>[
   esc(s.name),esc(s.configured?'등록':'미설정'),esc(s.collected_at||'—'),esc(s.reference||'—'),esc(s.last_error||'—'),'<a target="_blank" rel="noopener noreferrer" href="'+esc(s.source_url)+'">공식 출처</a>'
  ]),true));
 }
 if(view==='validation'){
  const d=await api('/api/validation/cohort?as_of='+encodeURIComponent(ctx().as_of));
  const names={matched:'일치',uncollected:'미수집',missing:'수치 미확인',source_pending:'원문 검토 필요',incorrect:'불일치',revision_review:'정정 대조 필요',after_cutoff:'기준일 이후',no_contradiction:'모순 없음',incorrect_scope:'범위 불일치',provenance_missing:'근거 미확인',identity_unresolved:'기업 식별 실패'};
  return head+panel('고정 검증 기업군 · '+esc(d.as_of),'<div class="panel-body"><p class="small muted">'+esc(d.limitation)+'</p><div class="filing-scorecard">'+Object.entries(d.counts).map(([k,v])=>'<div><span class="small muted">'+esc(names[k]||k)+'</span><strong>'+v+'건</strong></div>').join('')+'</div>'+table(['검증 기업',...d.coverage[0].periods.map(p=>p.year+(p.quarter===4?'':' Q'+p.quarter))],d.coverage.map(c=>[esc(c.issuer),...c.periods.map(p=>esc('연 '+p.scopes.CFS+' / 별 '+p.scopes.OFS))]),true)+'<p class="small muted">연결 / 별도 근거 있는 서로 다른 재무항목 수</p>'+table(['기업','연도','검증 항목','기대값','운영값','검증 결과','검증 원문'],d.checks.map(r=>[esc(r.issuer),r.year||'—',esc(r.metric),esc(r.expected??'—'),esc(r.actual??'—'),esc(names[r.status]||r.status),'<a target="_blank" rel="noopener noreferrer" href="'+esc(r.source)+'">원문</a>']),true)+'</div>');
 }
 if(view==='jobs'){const jobs=await api('/api/jobs');return head+panel('수집 이력','<div class="panel-body">'+uiSearchList('jobs','작업명 또는 상태 검색',jobs.map(j=>({...j,search:j.operation+' '+j.status})),j=>'<div class="ui-doc-row"><div><strong>'+esc(j.operation)+'</strong><small>'+esc(j.started_at.slice(0,16))+'</small></div>'+badge(j.status,j.status==='failed'?'red':j.status==='completed'?'green':'amber')+'</div>')+'</div>')}
 if(view==='risk'){const config=await api('/api/risk-config');state.config=config;return head+panel('위험 모델 설정','<div class="panel-body">'+table(['영역','가중치'],Object.entries(config.weights).map(([k,v])=>[k,v+'%']))+'<button class="form-line" data-action="risk-config">가중치·임계값 수정</button></div>')}
 if(view==='display')return head+panel('원문 근거 표시','<div class="panel-body">'+uiSourcesPreference()+'</div>');
 if(view==='backup')return head+await storagePanel()+workspaceBackupPanel();
 return head+(state.collection?.status==='unverified'?panel('수집 상태 · '+state.collection.name,empty('수집 상태 확인 필요',state.collection.detail?.reason||'','<button data-action="resume-collection">다시 확인</button><button data-action="release-collection">상태 확인 종료</button>')):'')+panel('자료 수집','<div class="panel-body toolbar"><button data-action="dart-companies">기업 목록 갱신</button><button data-action="dart-financials">재무자료 수집</button><button data-action="dart-document">원문 수집</button></div>');
}

async function sourceModal(id){const d=await api('/api/documents/'+id);
 const supplemental=['DART 심층 추가 탐색','KDI 경제정보센터 연구자료 요약'].includes(d.provider);
 let content='<pre>'+esc(d.content)+'</pre>';
 if(supplemental)try{const source=JSON.parse(d.content);content='<p class="small muted">'+esc(source.source_kind||'추가 탐색 자료')+'</p>'+
  (source.sections||[]).map(s=>'<h3>'+esc(s.heading)+'</h3><pre>'+esc(s.body)+'</pre>').join('')+(source.summary?'<pre>'+esc(source.summary)+'</pre>':'')}catch{}
 showModal('원문 근거 확인',`<div class="chip-row">${badge(d.source_type,d.source_type==='언론 보도'?'amber':'')}${badge(supplemental?'추가 탐색 · 재무수치와 별도':d.scope)}${badge(d.provider)}</div><h3>${esc(d.title)}</h3><p class="small">${supplemental?'자료 공개일':'기준일'} ${esc(d.reference_date)} / 공표일 ${esc(d.published_at)} / 수집일 ${esc(d.collected_at)}</p><p class="small">문서 식별 ${esc(d.external_id||'미확인')} / 정정 대상 ${esc(d.revision_of||'없음')}</p>${d.url?`<a href="${esc(d.url)}" target="_blank" rel="noopener">공식 원문 열기</a>`:''}${content}`,null)}

function markDirty(){state.dirty=true;if($('#dirty'))$('#dirty').textContent='저장하지 않은 편집 내용'}
async function saveReport(){if(!state.report)return;state.report=await api('/api/reports/'+state.report.report_id,{expected_version:state.report.version,sections:state.report.sections,reason:'문단·표·차트 직접 편집'},'PUT');state.dirty=false;toast('보고서 새 버전이 저장되었습니다.')}
async function createReport(collect=false){
 const keys=$$('.report-section:checked').map(x=>x.value);
 if(!keys.length)throw Error('조사 항목을 하나 이상 선택하십시오.');
 const peers=$$('input[name="report-peer"]:checked').map(x=>x.value);
 if(peers.length>10)throw Error('비교 기업을 최대 10개 선택하십시오.');
 const request={company_id:state.company,start_year:+$('#report-start').value,end_year:+$('#report-end').value,
  as_of:ctx().as_of,scope:ctx().scope,exclude_news:ctx().exclude_news,sections:keys,
  template_id:Number($('#report-template').value)||null,peer_ids:peers,auto_evidence:$('#report-auto-evidence').checked};
 if(collect&&!state.demo)await collectRange(request);
 else await window.CIProgress.run('저장된 공시로 보고서를 작성합니다.',()=>finishReport(request));
}

async function refreshReport(keys=null,asof=null){
 if(state.dirty)await saveReport();
 const r=state.report;
 state.report=await api(`/api/reports/${r.report_id}/refresh`,{as_of:asof||$('#report-review-date')?.value||r.context.as_of,
  keys,expected_version:r.version});
 await render();
}
async function compareReportVersions(){
 const r=state.report,versions=await api(`/api/reports/${r.report_id}/versions`);
 if(versions.length<2)return;
 const opts=(selected)=>versions.map(v=>`<option value="${v.version}" ${v.version===selected?'selected':''}>v${v.version} · ${esc(v.reason)}</option>`).join('');
 showModal('보고서 버전 비교',`<div class="form-row"><label>이전 버전<select id="diff-from">${opts(versions.at(-2).version)}</select></label>
  <label>이후 버전<select id="diff-to">${opts(versions.at(-1).version)}</select></label></div><div id="report-version-changes"></div>`,
  '비교',async()=>{
   const from=$('#diff-from').value,to=$('#diff-to').value;
   if(from===to)throw Error('다른 두 버전을 선택하십시오.');
   const result=await api(`/api/reports/${r.report_id}/diff?v1=${from}&v2=${to}`);
   const changed=result.sections.filter(section=>section.changed);
   $('#report-version-changes').innerHTML=changed.length?changed.map(section=>`<h3>${esc(section.title)}</h3>`+
    (section.changes?.length?table(['항목','이전','이후','변경'],section.changes.map(item=>[item.label,item.before??'—',item.after??'—',item.kind])):'')+
    (section.diff?`<details><summary>상세 변경 보기</summary><pre>${esc(section.diff)}</pre></details>`:'')).join(''):
    '<p class="small">내용이 같은 버전입니다.</p>';
  });
}

function sourceFields(){return `<div class="form-row"><label>기관·자료 제공자<input id="src-provider" placeholder="금융감독원, 기업명, 인증기관 등"></label><label>출처 유형<select id="src-type">${['기업 공시','공공기관 공식 데이터','기업 공식 발표','신용평가사 자료','언론 보도','사용자 입력'].map(x=>`<option>${x}</option>`).join('')}</select></label></div><div class="form-line"><label>자료명<input id="src-title"></label></div><div class="form-line"><label>원문 URL<input id="src-url" type="url" placeholder="https://"></label></div><div class="form-row"><label>기준일<input id="src-date" type="date" value="${ctx().as_of}"></label><label>공표일<input id="src-pub" type="date" value="${ctx().as_of}"></label><label>접수번호·자료 식별자<input id="src-receipt"></label></div>`}
function readSource(content=''){if(!$('#src-provider').value||!$('#src-title').value)throw Error('자료 제공자와 자료명을 입력하십시오.');return {company_id:state.company,provider:$('#src-provider').value,title:$('#src-title').value,url:$('#src-url').value,external_id:$('#src-receipt').value,source_type:$('#src-type').value,reference_date:$('#src-date').value,published_at:$('#src-pub').value,scope:ctx().scope,content}}
const recFields={workforce:[['role','직군'],['count','인원 (명)','number'],['population','집계 범위'],['as_of','인원 기준일','date']],technology:[['title','기술·과제명'],['description','확인된 내용']],patent:[['title','특허명'],['application_id','출원번호'],['family_id','특허 패밀리'],['country','국가'],['legal_status','법적 상태'],['ipc','IPC/CPC']],quality:[['description','확인된 분석 역량'],['equipment','장비 모델'],['analyte','분석 대상'],['method','시험방법'],['matrix','시료·매질'],['metric_type','지표유형 (검출한계 등)'],['value','수치','number'],['unit','단위']],event:[['title','사건명'],['occurred_at','발생일','date'],['stage','진행상태 (계획/집행/준공/가동)'],['event_type','분류 (expansion 등)']],relation:[['relation_type','관계 유형'],['product','관련 제품·공정'],['fact','확인된 사실'],['action','영향 및 검토사항'],['evidence','관계 근거']],profile:[['description','공식 사업·제품 설명']]};
function addRecord(cat){showModal('공식 조사 근거 등록',`<p class="small muted">공식 자료의 기준일과 원문 위치를 확인한 뒤 등록하십시오. 채용공고 건수는 인력 수가 아닙니다.</p><div class="form-row"><label>조사 항목<select id="record-cat">${Object.keys(recFields).map(k=>`<option value="${k}" ${k===cat?'selected':''}>${({workforce:'인력',technology:'연구개발·기술',patent:'특허',quality:'품질·분석',event:'사업동향',relation:'기업 관계',profile:'사업현황'})[k]}</option>`).join('')}</select></label><label>자료 상태<select id="record-state"><option>확인</option><option>미확인</option></select></label></div><div id="record-fields" class="form-line">${recordFields(cat)}</div><div class="divider"></div>${sourceFields()}`, '근거 등록',async()=>{const category=$('#record-cat').value,payload={};recFields[category].forEach(([k,label,type])=>{const v=$('#rec-'+k).value;if(type==='number')payload[k]=v===''?null:Number(v);else if(v!=='')payload[k]=v});if(category==='relation')payload.confirmed=Boolean(payload.evidence);await api('/api/import?demo='+state.demo,{document:readSource(),records:[{category,record_key:payload.application_id||payload.role||payload.title||payload.product||'근거-'+Date.now(),payload,state:$('#record-state').value}]});closeModal();toast('출처와 조사 결과가 저장되었습니다.');await render()})}
function recordFields(cat){return `<div class="form-row">${recFields[cat].map(([k,label,type])=>`<label>${label}<input id="rec-${k}" type="${type||'text'}" ${type==='number'?'step="any"':''} ${type==='date'?`value="${ctx().as_of}"`:''}></label>`).join('')}</div>`}
async function noteModal(id){const n=await api('/api/note/'+id+'/candidates');state.candidateNote=n;showModal(n.note.title,`<div class="chip-row">${sourceBtn(n.note.document_id)}${badge(n.note.review_status)}</div><pre>${esc(n.note.body)}</pre>${n.candidates.map((c,i)=>`<h3>표 ${i+1}</h3><p class="small muted">${esc(c.locator)} / ${c.merged_cells?'병합 셀 검토 필요':'구조 추출'} / 단위 후보 ${esc(c.unit_candidate||'미식별')}</p>${table(c.raw_rows[0]||[],c.raw_rows.slice(1,20))}<button class="form-line" data-analyse-candidate="${i}">이 표의 집계 기준 검토</button>`).join('')}`,null)}
function datasetModal(dataset){const d=dataset;const periods=d.periods||[];showModal('주석 수치·집계 기준 검토',`<p class="small muted">원문과 대조하십시오. 잘못된 기간·단위·총계는 구성비, 변화율 및 경보에 영향을 줍니다.</p><div class="form-row"><label>표 제목<input id="ds-title" value="${esc(d.title)}"></label><label>주석 분류<select id="ds-topic">${[['geography','지역별 매출'],['segment','사업부문·제품'],['customer','고객 집중도'],['cost','비용구조'],['inventory','재고자산'],['receivable','매출채권'],['ppe','유형자산'],['intangible','무형·개발비'],['debt','차입·만기'],['fx','외화·민감도'],['related','특수관계자'],['guarantee','담보·보증'],['going_concern','계속기업'],['subsequent','후속사건']].map(([k,t])=>`<option value="${k}" ${k===d.topic?'selected':''}>${t}</option>`).join('')}</select></label><label>공시 단위<select id="ds-unit"><option value="">단위 확인 필요</option>${['원','천원','백만원','억원','%','배','명'].map(u=>`<option ${d.unit===u?'selected':''}>${u}</option>`).join('')}</select></label></div><div class="form-line"><label>집계 기준 (예: 고객 소재지, 계속영업 매출)<input id="ds-def" value="${esc(d.definition||'')}"></label></div><p class="small muted">기간은 YYYY 또는 YYYYQ1 형식, 시간순으로 입력하십시오. 값이 없으면 빈칸으로 두십시오.</p><div class="table-wrap"><table><thead><tr><th>항목</th>${periods.map((p,i)=>`<th><input class="ds-period" value="${esc(p)}" style="width:95px"></th>`).join('')}<th>총계 행</th></tr></thead><tbody>${d.rows.map((r,ri)=>`<tr><td><input class="ds-label" value="${esc(r.label)}"></td>${r.values.map((v,ci)=>`<td><input class="ds-value" data-ri="${ri}" data-ci="${ci}" type="number" step="any" value="${v===null?'':esc(v)}" style="width:110px"></td>`).join('')}<td><input type="checkbox" class="ds-total" data-ri="${ri}" ${r.is_total?'checked':''}></td></tr>`).join('')}</tbody></table></div><div class="form-line"><label class="check"><input id="ds-change" type="checkbox" ${d.classification_changed?'checked':''}>기간 중 분류·범위 변경 있음</label><label>변경사항<input id="ds-change-note" value="${esc(d.change_note||'')}"></label></div>`, '원문 대조 후 분석',async()=>{let data={...d,title:$('#ds-title').value,topic:$('#ds-topic').value,unit:$('#ds-unit').value,definition:$('#ds-def').value,periods:$$('.ds-period').map(x=>x.value.trim()),classification_changed:$('#ds-change').checked,change_note:$('#ds-change-note').value};data.rows=d.rows.map((r,i)=>({label:$$('.ds-label')[i].value,values:$$(`.ds-value[data-ri="${i}"]`).map(x=>x.value===''?null:+x.value),is_total:$$('.ds-total')[i].checked}));let result=await api('/api/note-datasets',data);state.activeDataset=result.id;closeModal();await render();toast('주석 데이터셋을 저장하고 구성을 분석했습니다.')})}
function candidateDataset(i){const n=state.candidateNote,c=n.candidates[i];const grid=c.raw_rows;const cols=grid[0].length-1;if(cols<1)throw Error('수치 열을 식별하지 못했습니다.');const value=s=>{const clean=String(s||'').replace(/[ ,]/g,'').replace(/^\((.*)\)$/,'-$1');return clean!==''&&clean!=='-'&&Number.isFinite(+clean)?+clean:null};return {title:n.note.title,topic:c.topics[0]||'segment',unit:c.unit_candidate||'',scope:ctx().scope,definition:'',periods:grid[0].slice(1).map(x=>(String(x).match(/20\d{2}/)||[''])[0]),rows:grid.slice(1).filter(r=>r.length===cols+1).map(r=>({label:r[0],values:r.slice(1).map(value),is_total:/^(합계|총계|계)$/.test(r[0].replace(/\s/g,''))})),document_id:n.note.document_id,note_id:n.note.id,table_locator:c.locator,classification_changed:false}}
async function insertNoteModal(){const reports=await api('/api/reports?demo='+state.demo);const list=reports.filter(r=>r.company_id===state.company);const n=await api(`/api/notes/${state.company}?${qs()}`);if(!list.length)throw Error('먼저 같은 기업의 보고서 초안을 생성하십시오.');if(!n.datasets.length)throw Error('삽입할 주석 표의 집계 기준을 먼저 검토하십시오.');showModal('주석 분석을 보고서에 추가',`<div class="form-line"><label>보고서<select id="insert-report">${list.map(r=>`<option value="${r.id}" ${r.id===state.report?.report_id?'selected':''}>${esc(r.title)} v${r.version}</option>`).join('')}</select></label></div><div class="form-line"><label>분석 데이터셋<select id="insert-dataset">${n.datasets.map(d=>`<option value="${d.id}" ${d.id===state.activeDataset?'selected':''}>${esc(d.data.title)}</option>`).join('')}</select></label></div><div class="form-line"><label>삽입 항목<select id="insert-section">${sections.map(([k,t])=>`<option value="${k}" ${k==='financial'?'selected':''}>${t}</option>`).join('')}</select></label></div><div class="toolbar"><label class="check"><input id="insert-table" type="checkbox" checked>표</label><label class="check"><input id="insert-chart" type="checkbox" checked>차트</label><label class="check"><input id="insert-analysis" type="checkbox" checked>분석 문단과 원문 위치</label></div>`,'새 버전으로 추가',async()=>{if(state.dirty)await saveReport();const rid=+$('#insert-report').value;const r=await api(`/api/reports/${rid}/insert-note`,{dataset_id:+$('#insert-dataset').value,section_key:$('#insert-section').value,include_table:$('#insert-table').checked,include_chart:$('#insert-chart').checked,include_analysis:$('#insert-analysis').checked});state.report=r;state.dirty=false;state.route='reports';closeModal();await render();toast('선택한 주석 분석을 보고서 새 버전에 추가했습니다.')})}
async function collectRange(reportRequest=null,reportRefresh=null){
 if(state.demo)throw Error('공시를 수집할 실제 기업을 선택하십시오.');
 if(['starting','running','unverified'].includes(state.collection?.status))throw Error('진행 중인 수집의 상태를 먼저 확인하십시오. 설정 · 자료 수집에서도 다시 확인할 수 있습니다.');
 const c=ctx(),request=reportRequest||reportRefresh;
 const start=request?.start_year??Number($('#report-start')?.value||filingStartYear(c.year));
 const end=request?.end_year??+($('#report-end')?.value||c.year);
 const cid=request?.company_id||state.company;
 const quarter=request?4:c.quarter;
 const progressId=window.CIProgress.begin('공식 재무·주석 자료를 수집합니다.',{kind:'job',
  detail:companyName()+' · '+start+'~'+end+'년',total:end-start+1,completed:0});
 const previous=state.collection;
 const requestId=typeof crypto!=='undefined'&&crypto.randomUUID?crypto.randomUUID():Date.now().toString(36)+'-'+Math.random().toString(36).slice(2);
 const payload={company_id:cid,start_year:start,end_year:end,scope:request?.scope||c.scope,as_of:request?.as_of||c.as_of,include_notes:true,include_business:quarter===4,
  quarter,include_credit:Boolean(request),only_missing:Boolean(reportRequest),recheck:Boolean(reportRefresh),request_id:requestId};
 const current={status:'starting',company_id:cid,name:companyName(),detail:{results:[]},reportRequest,reportRefresh,progressId,total:end-start+1,payload};
 state.collection=current;
 try{
  if(state.company===cid)await render();
  const response=await api('/api/dart/collect/start',payload);
  if(state.collection!==current)return;
  if(!response.job_id){const error=Error('수집 작업 번호를 확인하지 못했습니다.');error.code='request_timeout';throw error}
  Object.assign(current,{id:response.job_id,status:'running',operation:response.operation,startedAt:response.started_at,deadline:Date.now()+300000,reconnect:false});
  void pollCollection();
  if(state.company===cid)await render();
 }catch(error){
  if(state.collection!==current)return;
  // An ambiguous network failure can happen after the server started the
  // job. Keep its original idempotency key; a retry connects, not duplicates.
  const uncertain=['network_error','request_timeout','server_changed','database_busy'].includes(error.code)||[502,503,504].includes(error.status);
  if(uncertain){current.status='unverified';current.reconnect=true;current.detail={reason:error.message,results:[]}}
  else state.collection=previous;
  window.CIProgress.complete(progressId,{title:uncertain?'자료 수집 상태 확인 필요':'자료 수집을 시작하지 못했습니다.',detail:error.message,error:true,minimized:state.company!==cid});
  if(state.company===cid||state.route==='settings')await render();
  throw error;
 }
}

async function companyLanding(){const list=await api('/api/reports?demo='+state.demo);return heading('기업 검색','','<button class="primary" data-action="company-add">기업 검색</button>')+panel('저장된 보고서',list.length?table(['기업조사 보고서','버전','작업'],list.map(r=>[esc(r.title),'v'+r.version,`<button class="textlink" data-open-report="${r.id}">보고서 열기</button>`]),true):empty('저장된 보고서 없음',''))}
function openCompanySearch(query=''){cancelCatalogSearch();showModal(state.route==='compare'?'비교 기업 검색·추가':'공식 기업 검색·조사 대상 지정',`<p class="small muted">OpenDART 공식 기업 목록에서 조회합니다. 최초 검색은 목록 다운로드로 시간이 걸릴 수 있습니다.</p><div class="toolbar"><input class="search-field" id="company-search" placeholder="기업명 또는 6자리 종목코드" value="${esc(query)}"><button class="primary" data-action="company-search">검색</button></div><div id="company-search-results" aria-live="polite"></div>`,null);state.companySearchOpen=true;window.CIProgress.setForegroundBlocked?.(true);$('#company-search').focus()}
let catalogSearchSequence=0;
function cancelCatalogSearch(){
 catalogSearchSequence++;
 if(state.catalogTimer)clearTimeout(state.catalogTimer);
 if(state.catalogProgressId)window.CIProgress.end(state.catalogProgressId);
 state.catalogTimer=null;state.catalogProgressId=null;
}
function catalogSearchCurrent(token,query,box){return token===catalogSearchSequence&&$('#company-search-results')===box&&$('#company-search')?.value.trim()===query}
async function searchCompany({recovery=0,deadline=Date.now()+180000,completedScans=0}={}){
 const q=$('#company-search').value.trim();if(!q)throw Error('기업명 또는 종목코드를 입력하십시오.');
 cancelCatalogSearch();
 const token=catalogSearchSequence,box=$('#company-search-results');
 const current=()=>catalogSearchCurrent(token,q,box);
 box.innerHTML='<div class="loading">OpenDART 공식 기업 목록을 조회하고 있습니다…</div>'+(typeof activityMarkup==='function'?activityMarkup('기업 검색','공식 고유번호 목록 조회 중'):'');
 try{
  if(Date.now()>deadline)throw Error('기업 목록 확인 시간이 초과되었습니다. 다시 검색해 주세요.');
  const data=await api('/api/companies/search?q='+encodeURIComponent(q));
  if(!current())return;
  if(data.status==='indexing'){
   if(completedScans>=1||Date.now()>deadline)throw Error('기업 목록 갱신 후에도 조회 결과를 확인하지 못했습니다. 다시 검색해 주세요.');
   box.innerHTML='<div class="loading">공식 기업 목록을 준비하고 있습니다. 창을 닫거나 다른 검색을 시작할 수 있습니다.</div>'+(typeof activityMarkup==='function'?activityMarkup('기업 목록','서버 작업 상태 확인 중'):'');
   void pollCatalog(data.job_id,q,null,token,deadline,recovery,box,data.operation,completedScans,data.started_at);return;
  }
  box.innerHTML=`<p class="small">${esc(data.source)} · 결과 ${data.results.length}개${data.results.length===50?' (상위 50개, 검색어를 구체화하십시오.)':''}</p>`+(data.results.length?table(['법인명','종목코드','DART 고유번호','선택'],data.results.map(c=>[esc(c.name),esc(c.stock_code||'비상장'),esc(c.corp_code),`<button class="textlink" data-watch="${esc(c.id)}">${state.route==='compare'?'비교에 추가':'조사 대상 지정'}</button>`]),true):empty('공식 목록에 검색 결과가 없습니다.','정식 법인명 또는 종목코드로 다시 검색하십시오.'))+(data.catalog_complete===false?'<p class="small muted">현재까지 확인된 공식 기업입니다. 전체 목록은 준비 중입니다.</p>':'');
 }catch(e){if(current())box.innerHTML=empty('공식 기업 검색 실패',e.message,'<button data-action="company-search">다시 검색</button>');else return;throw e}
}
async function pollCatalog(jobId,query,progressId,token,deadline,recovery,box,operation,completedScans=0,startedAt=null){
 const current=()=>catalogSearchCurrent(token,query,box);
 if(!current()){if(progressId)window.CIProgress.end(progressId);return}
 try{
  if(Date.now()>deadline)throw Error('기업 목록 확인 시간이 초과되었습니다. 다시 검색하면 진행 상태에 연결합니다.');
  const job=await api('/api/jobs/'+jobId);
  if(!current()){if(progressId)window.CIProgress.end(progressId);return}
  if(Date.now()>=deadline&&job.status==='running')throw Error('기업 목록 확인 시간이 초과되었습니다. 다시 검색하면 진행 상태에 연결합니다.');
  if((operation&&job.operation!==operation)||(startedAt&&job.started_at!==startedAt)){const e=Error('수집 작업이 교체되었습니다.');e.status=404;throw e}
  if(job.status==='running'){
   if(Array.isArray(job.progress)&&job.progress.length)window.CIProgress.paintActivity?.(box.querySelector?.('[data-progress-activity]'),job.progress.map(r=>({label:'기업 목록',text:r.label,state:'running'})));
   state.catalogTimer=setTimeout(()=>pollCatalog(jobId,query,progressId,token,deadline,recovery,box,operation,completedScans,startedAt),2500);return}
  if(job.status==='completed'){if(progressId)window.CIProgress.end(progressId);state.catalogProgressId=null;await searchCompany({recovery,deadline,completedScans:completedScans+1}).catch(()=>{});return}
  if(job.status==='interrupted'){const e=Error('서버가 재시작되었습니다.');e.status=404;throw e}
  throw Error(job.detail?.reason||'공식 기업 목록을 확인하지 못했습니다.');
 }catch(e){
  if(progressId)window.CIProgress.end(progressId);
  if(!current())return;
  state.catalogProgressId=null;
  if(recovery<1&&(e.status===404||e.code==='server_changed')){
   state.serverGeneration=null;
   if(typeof v2State!=='undefined')v2State.prepared.clear();if(typeof uiInvalidate==='function')uiInvalidate();
   await searchCompany({recovery:recovery+1,deadline,completedScans}).catch(()=>{});return;
  }
  box.innerHTML=empty('공식 기업 목록 조회 실패',e.message,'<button data-action="company-search">다시 검색</button>');
 }
}

async function selectSearchCompany(cid){
 const sequence=catalogSearchSequence,searchBox=$('#company-search-results');
 const current=()=>sequence===catalogSearchSequence&&state.companySearchOpen&&$('#company-search-results')===searchBox;
 if(state.dirty)await saveReport();
 if(!current())return;
 await api('/api/companies/'+encodeURIComponent(cid)+'/watch',{watched:true});
 if(!current())return;
 const comparing=state.route==='compare';
 // Invalidate the prior view before changing the company. It may still be
 // downloading and must not overwrite or restore the old loading dialog.
 ++renderId;
 if(renderProgressId){window.CIProgress.end(renderProgressId);renderProgressId=null}
 if(!comparing){rememberCompanyScope();state.company=cid;state.demo=false;state.report=null;state.route='v2-summary';state.filingTab='notes';sessionStorage.setItem('ci-company',cid)}
 const selectedToken=renderId;
 closeModal();
 // The result is selected: only the new view's inline status may remain.
 setPageLoading(loadingView('기업 자료 확인 중'));
 try{
  await loadCompanies(()=>selectedToken===renderId);
  if(selectedToken!==renderId)return;
  if(comparing)addCompareCompany(cid);
  await render();
  if(!comparing&&state.company===cid)toast('조사 기업을 지정했습니다.');
 }catch(e){
  if(selectedToken===renderId){$('#main').innerHTML=panel('기업 자료 확인 실패',empty('자료를 다시 확인하십시오.',e.message,'<button data-action="reload">다시 확인</button>'));$('#main').setAttribute('aria-busy','false')}
  throw e;
 }
}

async function finishReport(request,{background=false}={}){
 const token=renderId,company=state.company,route=state.route;
 const r=await api('/api/reports',request);
 if(background||token!==renderId||state.company!==company||state.route!==route){
  toast('보고서 초안을 저장했습니다. 보고서 메뉴에서 확인하십시오.');return r;
 }
 state.company=request.company_id;state.report=r;state.dirty=false;state.route='reports';await loadCompanies();await render();toast('수집된 근거로 초안을 생성했습니다. 누락 항목과 판단 근거를 검토하십시오.');return r;
}
function collectionCard(){const j=state.collection;if(!j)return '';const detail=j.detail||{},rows=detail.results||[];const labels={collected:'공시 처리',reused:'보관 자료 확인',no_data:'공시 미확인',not_applicable:'해당 없음',parse_error:'파싱·검증 실패',currency_unverified:'외화 환산 검증 보류',source_error:'원문 수집 실패',scope_mismatch:'연결·별도 불일치',revision_pending:'정정 수치 미확보',after_cutoff:'기준일 이전 버전 미확보',failed:'수집 실패'};return '<div id="collection-progress">'+panel('공식 자료 수집 · '+j.name,`<div class="panel-body"><b>${j.status==='running'?`${detail.current_year||''}년 재무·공시 원문 수집 중`:'수집 처리 종료'}</b>${detail.reason?`<p class="negative">${esc(detail.reason)}</p>`:''}<p class="small muted">연도별 수집 결과와 실패 사유를 표시합니다. 공시가 없는 연도는 수치를 채우지 않습니다.</p>${table(['연도','재무','주석 원문','상세'],rows.map(r=>[r.year,labels[r.status]||r.status,r.notes_error?'수집 실패':r.notes?'추출 완료 / 검토 필요':'없음',r.reason||r.coverage?.gaps?.join(' · ')||r.notes_error||r.message||`${r.facts??0}개 수치`]))}</div>`)+'</div>'}
async function pollCollection(){
 clearTimeout(state.collectionTimer);
 const current=state.collection;if(!current||current.status!=='running'||current.polling)return;
 current.polling=true;
 try{
  if(current.deadline&&Date.now()>=current.deadline)throw Error('상태 확인 대기 시간이 초과되었습니다. 다시 확인하면 기존 작업에 연결합니다.');
  const job=await api('/api/jobs/'+current.id);if(state.collection!==current)return;
  if((current.operation&&job.operation!==current.operation)||(current.startedAt&&job.started_at!==current.startedAt)||(current.payload?.request_id&&job.detail?.request_id!==current.payload.request_id)){const e=Error('서버 재시작으로 수집 작업이 교체되었습니다. 원래 수집 조건으로 다시 연결하십시오.');e.status=404;throw e}
  const active=['running','starting','queued','pending'].includes(job.status);
  if(!active&&!['completed','failed','partial','partial_or_pending','interrupted'].includes(job.status))throw Error('수집 상태를 확인하지 못했습니다. 다시 확인해 주세요.');
  const detail=job.detail&&typeof job.detail==='object'?job.detail:{};
  const results=Array.isArray(detail.results)?detail.results:[];
  Object.assign(current,{status:active?'running':job.status,detail:{...detail,results}});
  const rows=results.map(r=>({label:r.year+'년',value:r.reason||r.coverage?.gaps?.join(' · ')||r.notes_error||r.message||(r.notes?'재무·원문 수집 완료':'재무 '+(r.facts??0)+'개 수치 확인')+(r.risk_monitor?' · '+r.risk_monitor:''),error:r.status==='failed'||!!r.notes_error||!!r.coverage?.gaps?.length}));
  window.CIProgress.update(current.progressId,{detail:active?`${current.name} · ${detail.current_year||''}년 공식 자료 확인 중`:current.name+' · 연도별 처리 결과',completed:rows.length,total:current.total,rows,activity:active?[{label:'연도별 공시',text:detail.current_year?detail.current_year+'년 공식 재무·원문 확인 중':'서버 작업 상태 확인 중',state:'running'}]:[],...(!active?{minimized:true}:{})});
  if(active){
   const box=$('#collection-progress');if(box)box.outerHTML=collectionCard();
   state.collectionTimer=setTimeout(pollCollection,2500);return;
  }
  const request=current.reportRequest;current.reportRequest=null;
  const refresh=current.reportRefresh;current.reportRefresh=null;
  const acquired=results.some(r=>['collected','reused','revision_pending'].includes(r.status));
  const success=job.status==='completed';
  // The server job has ended. Close its loading indicator immediately, not
  // after a potentially slow new analysis or report generation request.
  window.CIProgress.complete(current.progressId,{title:success?'공식 자료 수집 완료':'수집 결과 확인이 필요합니다.',detail:detail.reason||detail.credit?.gaps?.join(' · ')||(success?'확보된 원문과 표를 분석 화면에서 확인하십시오.':'일부 기간 또는 원문을 확보하지 못했습니다. 완료된 자료는 보존했습니다.'),error:!success,minimized:true});
  if(typeof uiInvalidate==='function')uiInvalidate();
  if(state.company===current.company_id)await render();
  toast(success?'공식 자료 수집 완료':'수집 결과 확인이 필요합니다.');
  if(state.collection!==current)return;
  if(request&&acquired){
   const background=state.company!==current.company_id||state.route!=='reports';
   try{await finishReport(request,{background})}catch(e){toast('수집은 종료되었습니다. 보고서 작성 실패: '+e.message)}
  }
  if(refresh&&state.route==='reports'&&state.report?.report_id===refresh.report_id&&acquired){
   try{await refreshReport(null,refresh.as_of)}catch(e){toast('수집은 종료되었습니다. 보고서 갱신 실패: '+e.message)}
  }
 }catch(e){
  if(state.collection!==current)return;
  if(current.status==='running'){
   current.status='unverified';
   if(e.status===404||['server_changed','company_not_found'].includes(e.code))current.reconnect=true;
  }
  current.detail={...current.detail,reason:e.message,results:current.detail?.results||[]};
  window.CIProgress.complete(current.progressId,{title:'수집 상태 확인이 필요합니다.',detail:e.message,error:true,minimized:state.company!==current.company_id});
  if(state.company===current.company_id||state.route==='settings')await render();
  toast(e.message);
 }finally{current.polling=false}
}
async function resumeCollection(){
 const current=state.collection;if(current?.status!=='unverified'||current.polling)return;
 window.CIProgress.end(current.progressId);current.status='starting';current.deadline=Date.now()+300000;
 current.progressId=window.CIProgress.begin('공시 수집 상태 확인 중',{kind:'job',detail:current.name,total:current.total,completed:current.detail?.results?.length||0});
 try{
  if(current.reconnect||!current.id){
   if(!current.payload)throw Error('원래 수집 조건을 확인할 수 없습니다. 상태 확인 종료 후 새로 수집하십시오.');
   if(typeof ensureCompanyReady==='function'){
    const restored=await ensureCompanyReady(current.company_id);
    if(restored?.id&&restored.id!==current.company_id)throw Error('기업 고유번호가 변경되었습니다. 상태 확인 종료 후 다시 수집하십시오.');
   }
   const response=await api('/api/dart/collect/start',current.payload);
   if(!response.job_id)throw Error('수집 작업 번호를 확인하지 못했습니다.');
   if(state.collection!==current)return;
   Object.assign(current,{id:response.job_id,operation:response.operation,startedAt:response.started_at,reconnect:false});
  }
  if(state.collection!==current)return;
  current.status='running';current.deadline=Date.now()+300000;
  await render();await pollCollection();
 }catch(e){
  if(state.collection!==current)return;
  current.status='unverified';current.detail={...current.detail,reason:e.message};
  window.CIProgress.complete(current.progressId,{title:'수집 연결 실패',detail:e.message,error:true,minimized:true});
  await render();toast(e.message);
 }
}

const actions={
 'resume-collection':resumeCollection,
 'release-collection':async()=>{
  const current=state.collection;if(current?.status!=='unverified')return;
  clearTimeout(state.collectionTimer);window.CIProgress.end(current.progressId);state.collection=null;
  toast('상태 확인을 종료했습니다. 서버에서 진행 중인 수집과 저장 자료는 유지됩니다.');await render();
 },
 'benchmark-run':()=>window.CIProgress.run('기업별 연간 공시를 대조합니다.',()=>runBenchmark()),
 'benchmark-fill':()=>fillBenchmark(),
 'benchmark-recheck':()=>fillBenchmark(true),
 'benchmark-report':()=>window.CIProgress.run('비교 조건과 공시 근거를 보고서에 반영합니다.',saveBenchmarkReport),
 'storage-check':()=>render(),
 'storage-sync':async()=>{
  const result=await api('/api/workspace/storage/sync',{});
  window.CIStorageLive?.refresh();
  toast(result.mode==='active'&&!result.error&&result.last_saved?'Turso에 변경 사항이 저장되었습니다.':'저장 상태를 확인해 주세요.');
  await render();
 },
 'workspace-restore':()=>workspaceRestoreDialog(),
 'workspace-subset':()=>downloadWorkspaceBackup(true),
 'workspace-all':()=>downloadWorkspaceBackup(false),
 'insert-filing-blocks':()=>filingBlockDialog(),
 'analyse-filings':()=>collectRange(),
 'filing-summary':async()=>{state.filingTab='notes';await render()},
 'filing-business':async()=>{state.filingTab='business';await render()},
 'filing-cash':async()=>{state.filingTab='cash';await render()},
 'compare-operating':async()=>{
  const ids=[...$('#compare-operating-companies').selectedOptions].map(option=>option.value);
  if(!ids.length||ids.length>5)throw Error('비교할 기업을 1~5개 선택하십시오.');
  const query=qs();
  const selected=state.companies.filter(company=>ids.includes(company.id));
  const result=await Promise.all(selected.map(async company=>({
   company,data:await api(`/api/operating-analysis/${company.id}?${query}`)
  })));
  const output=$('#compare-operating-result');
  if(output&&qs()===query){
   state.operatingComparison=result;
   output.innerHTML=compareOperatingSection(result);
  }
 },
 'filing-statements':async()=>{state.filingTab='statements';await render()},
 'filing-notes':async()=>{state.filingTab='notes';await render()},
 'filing-review':async()=>{state.filingTab='review';await render()},
 'theme':async()=>window.CITheme.toggle(),
 'reload':async()=>{await render({refresh:true})},
 'compare-run':async()=>{selectCompareCompanies();await render()},
 'compare-refresh':async()=>{selectCompareCompanies();await render({refresh:true})},
 'close-modal':async()=>closeModal(),
 'modal-submit':async()=>{if(state.pending)await state.pending()},
 'logout':async()=>{if(!state.authRequired)return;await api('/api/auth/logout',{});syncAuthControls(true,false);window.CIStorageLive?.stop();++renderId;window.CIProgress.suspend();$('#login').classList.remove('hidden')},
 'create-report':()=>createReport(false),
 'collect-create-report':()=>createReport(true),
 'collect-refresh-report':async()=>{
  if(state.dirty)await saveReport();
  const r=state.report,as_of=$('#report-review-date').value||r.context.as_of;
  await collectRange(null,{...r.context,as_of,report_id:r.report_id});
 },
 'select-sections':async()=>{$$('.report-section').forEach(x=>x.checked=true);reportSectionCount()},
 'report-home':async()=>{if(state.dirty)await saveReport();state.report=null;uiViews.reports='library';await render()},
 'save-report':async()=>{await saveReport();await render()},
 'refresh-report':()=>window.CIProgress.run('저장된 공시를 다시 분석합니다.',()=>refreshReport()),
 'diff-report':compareReportVersions,
 'export-report':async()=>{
  if(state.dirty)await saveReport();
  const fmt=$('#export-format').value;
  window.location.assign(`/api/reports/${state.report.report_id}/export/${fmt==='brief'?'pptx':fmt}?version=${state.report.version}${fmt==='brief'?'&brief=true':''}`);
 },
 'template':async()=>{showModal('기존 Word 양식 등록',`<div class="form-line"><label>양식명<input id="template-name" placeholder="기업조사 표준 양식"></label></div><label>Word 파일<input type="file" id="template-file" accept=".docx"></label><div class="report-intro" style="margin-top:20px">본문에서 각 항목을 넣을 위치에 {{overview}}, {{financial}}, {{rd}} 등을 기입하십시오. 회사명 {{company}}, 요약 {{executive_summary}}, 기준일 {{report_date}}를 지원합니다.</div>${table(['위치표시자','항목'],sections.map(([k,t])=>['{{'+k+'}}',t]))}<p class="small muted">표시자가 없는 양식은 기존 내용을 보존하고 뒤에 보고서를 추가합니다. 5MB 이하 DOCX를 지원합니다.</p>`,'양식 저장',async()=>{const file=$('#template-file').files[0];if(!file)throw Error('Word 양식을 선택하십시오.');if(file.size>5e6)throw Error('양식은 5MB 이하여야 합니다.');const base64data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);reader.onerror=reject;reader.readAsDataURL(file)});const result=await api('/api/templates',{name:$('#template-name').value||file.name,docx_base64:base64data});closeModal();await render();toast(result.review_status)})},
 'collect-report':()=>collectRange(),'collect-notes':()=>collectRange(),
 'search-company':async()=>{openCompanySearch($('#company-query').value);if($('#company-query').value.trim())await searchCompany()},
 'check-dart':async()=>{const r=await api('/api/dart/check',{});await render();toast(r.message)},
 'add-note-to-report':insertNoteModal,
 'import-note':async()=>{showModal('주석 원문 등록',sourceFields()+`<div class="form-line"><label>공시 HTML/XML 파일<input id="note-file" type="file" accept=".html,.htm,.xml,.txt"></label></div><p class="small muted">원문은 보존하며 표 추출 결과는 검토 대상으로 표시합니다. 5MB 이하 UTF-8 문서를 사용하십시오.</p>`,'원문 추출',async()=>{const f=$('#note-file').files[0];if(!f||f.size>5e6)throw Error('5MB 이하 원문 파일을 선택하십시오.');const text=await f.text();const result=await api('/api/import?demo='+state.demo,{document:readSource(text),parse_notes:true});closeModal();await render();toast('추출한 주석 후보 '+(result.notes||0)+'건')})},
 'import':async()=>{showModal('재무 확인 자료 등록',`<p class="small muted">금액을 KRW 원으로 변환한 JSON 파일을 등록하십시오. 출처·기준일·공표일·재무범위·원문 위치가 필요합니다. 예제 형식은 배포 패키지 examples에 있습니다.</p><label>검증 자료 파일<input type="file" id="bundle-file" accept=".json"></label>`,'자료 등록',async()=>{const f=$('#bundle-file').files[0];if(!f||f.size>5e6)throw Error('5MB 이하 JSON 자료 파일을 선택하십시오.');const bundle=JSON.parse(await f.text());bundle.document.company_id=state.company;await api('/api/import?demo='+state.demo,bundle);closeModal();await render();toast('자료가 등록되었습니다.')})},
 'financial-csv':async()=>window.location.assign(`/api/financials/${state.company}/csv?${qs()}`),
 'edit-dataset':async()=>{const d=await api('/api/note-datasets/'+state.activeDataset);datasetModal(d.data)},
 'search-notes':async()=>{const data=await api(`/api/notes/${state.company}?${qs({q:$('#note-search').value})}`);$('#note-results').innerHTML=table(['주석','분류','확인'],data.notes.map(n=>[esc(n.title),esc(n.standard_key),`<button class="textlink" data-note="${n.id}">표·원문</button>`]),true)},
 'risk-refresh':async()=>{
  const company_id=state.company,c=ctx();
  const result=await api(`/api/risk/${company_id}/disclosures`,{as_of:c.as_of,scope:c.scope,sync_financials:true});
  if(state.company!==company_id||state.route!=='risk'||ctx().scope!==c.scope||ctx().as_of!==c.as_of)return;
  state.creditSync={company_id,...result};
  if(result.evaluated_period){
   const {year,quarter}=result.evaluated_period;
   $('#year').value=year;
   $('#period').value=quarter===4?'annual':'ytd';
   $('#quarter').value=quarter;
   updateQuarterInput();
  }
  await render();toast(result.gaps.length?'공시 확인 완료 · 추가 확인 항목 있음':'최신 공시로 위험신호를 확인했습니다.');
 },
 'monitor':async()=>{const c=ctx();const r=await api(`/api/risk/${state.company}/monitor`,{as_of:c.as_of,year:c.year,quarter:c.quarter,scope:c.scope,demo:c.demo});toast(r.state);await render()},
 'risk-history':async()=>{const r=await api(`/api/risk/${state.company}/history?${qs()}`);showModal('과거 공개 시점 기반 분석',`<p class="small muted">${esc(r.limitation)}</p>`+table(['공개 시점','재무기간','위험 상태','확보율','발견 신호'],r.timeline.map(t=>[esc(t.as_of.slice(0,10)),t.year?`${t.year} Q${t.quarter}`:'자료 없음',t.headline?.kind==='event'?badge(t.headline.label,'red'):gradeBadge(t.headline?.label||t.grade),t.coverage+'%',t.signals.map(s=>`${esc(s.title)}<br><small>최초 ${esc(s.first_observed.slice(0,10))}</small>`).join('<br>')]),true),null)},
 'stress':async()=>{const a={sales_decline:+$('#stress-sales').value/100,margin_decline:+$('#stress-margin').value/100,extra_dso:+$('#stress-dso').value,refinance_ratio:+$('#stress-refinance').value/100,...(state.stressAdvanced||{})};const r=await api(`/api/risk/${state.company}/stress?${qs()}`,a);$('#stress-results').innerHTML=r.status==='insufficient'?`<div class="gaps">자료 부족: ${r.missing.map(esc).join(', ')}</div>`:table(['향후 기간','추정 자금 잔액 (억원)','계산 범위'],r.points.map(p=>[p.months+'개월',p.balance===null?'평가 유보':num(p.balance/1e8),p.reason||p.assumption]))+`<p class="small muted">${r.caveats.map(esc).join('<br>')}</p>`},
 'stress-advanced':async()=>{const defaults={contribution_margin:.3,raw_material_share:.5,raw_material_rise:0,inventory_rise:0,floating_debt:0,rate_rise:0,capex_multiplier:1,cb_put:0,cb_put_month:12,confirmed_credit:0,additional_funding:0,...state.stressAdvanced};const labels={contribution_margin:'공헌이익률 (0~1)',raw_material_share:'원재료비 비중 (0~1)',raw_material_rise:'원재료 가격 상승률 (0~3)',inventory_rise:'재고 증가율 (0~3)',floating_debt:'변동금리 부채 (원)',rate_rise:'추가 금리 (0~1)',capex_multiplier:'CAPEX 집행 배수',cb_put:'추가 CB 풋 원금 (원)',cb_put_month:'CB 풋 발생 개월',confirmed_credit:'확정 미사용 약정 (원)',additional_funding:'가정 추가 조달 (원)'};showModal('스트레스 테스트 전체 가정',`<div class="form-row">${Object.entries(defaults).map(([k,v])=>`<label>${labels[k]}<input class="advanced-stress" data-key="${k}" type="number" step="any" value="${v}"></label>`).join('')}</div><p class="small muted">차입금 만기와 CB 풋의 포함 여부를 확인해 중복 반영을 피하십시오.</p>`,'가정 저장',async()=>{state.stressAdvanced=Object.fromEntries($$('.advanced-stress').map(e=>[e.dataset.key,+e.value]));closeModal();toast('전체 가정을 저장했습니다. 가정 적용으로 결과를 계산하십시오.')})},
 'patent-save-rules':async()=>patentSaveRules(),
 'patent-save-aliases':async()=>patentSaveAliases(),
 'risk-config':async()=>{const cfg=await api('/api/risk-config');showModal('위험 모델 설정',`<h3>영역별 가중치 (합계 100)</h3><div class="form-row">${Object.entries(cfg.weights).map(([k,v])=>`<label>${esc(k)}<input class="config-weight" data-key="${k}" type="number" value="${v}"></label>`).join('')}</div><h3 style="margin-top:20px">임계값</h3><div class="form-row">${Object.entries(cfg.thresholds).map(([k,v])=>`<label>${esc(k)}<input class="config-threshold" data-key="${k}" type="number" step="any" value="${v}"></label>`).join('')}</div><p class="small muted">minimum_coverage는 0~1 비율입니다. 모델 검증 없이 부도확률로 해석하지 마십시오.</p>`,'설정 저장',async()=>{await api('/api/risk-config',{weights:Object.fromEntries($$('.config-weight').map(e=>[e.dataset.key,+e.value])),thresholds:Object.fromEntries($$('.config-threshold').map(e=>[e.dataset.key,+e.value]))},'PUT');closeModal();await render();toast('모델 설정이 저장되었습니다.')})},
 'dart-companies':async()=>{const r=await api('/api/dart/companies',{});await loadCompanies();await render();toast('공식 식별번호 '+r.count+'건 확인')},
 'dart-financials':async()=>{const c=ctx();const r=await api('/api/dart/financials',{company_id:state.company,year:c.year,quarter:c.quarter,scope:c.scope});showModal('재무 수집 결과',`<pre>${esc(JSON.stringify(r,null,2))}</pre>`,null)},
 'dart-document':async()=>{showModal('공시 접수번호로 원문 수집',`<p class="small">선택 기업: ${esc(companyName())}. 해당 기업의 접수번호인지 OpenDART 공시 목록에서 검증합니다.</p><label>공시 접수번호<input id="dart-receipt" inputmode="numeric" maxlength="14" placeholder="14자리 접수번호"></label>`,'공식 원문 수집',async()=>{const r=await api('/api/dart/document',{company_id:state.company,receipt:$('#dart-receipt').value,scope:ctx().scope});closeModal();await render();toast('공시 원문 '+r.documents.length+'건 추출. 수치와 범위를 검토하십시오.')})},
 'company-add':async()=>{openCompanySearch()},
 'company-search':searchCompany,
 'profile':async()=>{const c=await api('/api/company/jaewon');let profile=JSON.parse(c.profile);showModal('재원산업 사업 프로필',`<p class="small muted">이 메모는 사용자 입력입니다. 공식 근거를 연결하려면 별도로 사업·관계 근거를 등록하십시오.</p><label>사업·제품·공정·생산거점 메모<textarea id="profile-text">${esc(profile.memo||'')}</textarea></label>`,'프로필 저장',async()=>{await api('/api/company/jaewon/profile',{memo:$('#profile-text').value},'PUT');closeModal();toast('사용자 프로필을 저장했습니다.')})},
 'research':async()=>{const question=$('#research-question').value.trim();if(!question)throw Error('조사 질문을 입력하십시오.');const docs=await api(`/api/documents?company_id=${state.company}&${qs()}`);const keywords=question.split(/\s+/).filter(w=>w.length>=2);const matches=[];for(const d of docs.slice(-25)){const full=await api('/api/documents/'+d.id);const words=keywords.filter(w=>(full.content+' '+full.title).includes(w));if(words.length){let at=full.content.indexOf(words[0]);matches.push({...full,excerpt:full.content.slice(Math.max(0,at-120),Math.max(0,at-120)+700)})}}$('#research-results').innerHTML=`<div class="gaps">외부 AI 미연결. 저장된 최근 문서 최대 25건에서 문자 일치로 조사했습니다. 이 결과는 AI의 심층 해석이 아닙니다.</div>${matches.length?matches.map(m=>`<div class="form-line"><h3>${esc(m.title)}</h3>${sourceBtn(m.id)}<pre style="white-space:pre-wrap;font-size:13px">${esc(m.excerpt)}</pre></div>`).join(''):empty('질문에 대응하는 근거 미확보','공식 공시 원문과 인력·기술·품질 근거를 먼저 수집하십시오.','<button data-route="settings">수집 설정 열기</button>')}`},
 'backtest':async()=>riskReplayDialog(),
 'note-peer-compare':async()=>{const r=await api(`/api/note-datasets/${state.activeDataset}/compare?as_of=${ctx().as_of}`);showModal('동일 기준 주석 비교',`<p class="small muted">${esc(r.note)}</p>`+table(['기업','표','비교 가능 여부','근거'],r.peers.map(p=>[esc(p.company),esc(p.title),badge(p.comparable?'비교 가능':'비교 유보',p.comparable?'green':'amber'),sourceBtn(p.document_id)]),true)+r.peers.filter(p=>p.comparable).map(p=>`<h3>${esc(p.company)}</h3>${table(['항목',...r.selected.periods],p.rows.map(row=>[row.label,...row.values.map(v=>num(v))]))}`).join(''),null)},
 'quality-compare':async()=>{const data=await Promise.all(state.companies.map(async c=>({c,records:await api(`/api/records/${c.id}?${qs({category:'quality'})}`)})));const groups={};data.forEach(({c,records})=>records.forEach(r=>{const p=r.payload;if(!['analyte','matrix','method','unit','metric_type'].every(k=>p[k]))return;const key=['analyte','matrix','method','unit','metric_type'].map(k=>p[k]).join(' / ');(groups[key]??=[]).push({name:c.name,value:p.value,source:r.document_id})}));showModal('동일 분석 조건의 품질 자료',Object.entries(groups).map(([key,rows])=>`<h3>${esc(key)}</h3>${table(['기업','공개 수치','근거'],rows.map(r=>[esc(r.name),num(r.value),sourceBtn(r.source)]),true)}`).join('')||empty('동일 조건 자료 미확보','분석 대상·매질·시험방법·단위·지표유형이 같은 자료가 필요합니다.'),null)},
 'compare-details':async()=>{const rows=[];for(const k of ['revenue','operating_margin','cfo','debt_ratio','net_debt']){const vals=state.comparison.filter(x=>x.data.values[k]!==null).map(x=>x.data.values[k]).sort((a,b)=>a-b);const median=vals.length?(vals[Math.floor((vals.length-1)/2)]+vals[Math.floor(vals.length/2)])/2:null;for(const {company:c,data:f} of state.comparison)rows.push([esc(c.name),esc(f.labels[k]),metric(f.values[k],k),metric(median,k),f.values[k]!==null&&median!==null?metric(f.values[k]-median,k):'미확인'])}showModal('선택 기업군 중앙값과 격차','<p class="small muted">등록한 관심 기업군 기준이며 업종 전체 통계가 아닙니다. 미확인 기업은 중앙값에서 제외됩니다.</p>'+table(['기업','지표','수치','선택군 중앙값','절대 격차'],rows,true),null)}
};
const analysisActions={'compare-operating':'비교 기업의 생산·연구개발 공시를 확인합니다.','stress':'현금흐름 스트레스 시나리오를 계산합니다.','risk-refresh':'최근 공식 신용사건과 재무제표 주석을 확인합니다.','monitor':'재무위험 신호를 점검합니다.','risk-history':'과거 공개 시점의 위험을 비교합니다.','note-peer-compare':'주석 표의 비교 기준을 확인합니다.','check-dart':'OpenDART 연결을 확인합니다.','dart-companies':'공식 기업 목록을 동기화합니다.','dart-financials':'선택 기간의 재무정보를 수집합니다.','modal-submit':'입력 자료를 확인하고 처리합니다.'};
for(const [key,title] of Object.entries(analysisActions)){const work=actions[key];if(work)actions[key]=(...args)=>window.CIProgress.run(title,()=>work(...args))}
document.addEventListener('click',async e=>{const el=e.target.closest('button,[data-route]');if(!el||el.disabled)return;const wasDisabled=el.disabled;try{el.disabled=true;
 if(el.hasAttribute('data-ui-more')){uiFilterList(el.closest('[data-ui-list]'),true);return}
 if(el.dataset.uiGroup){if(el.dataset.route&&state.dirty)await saveReport();if(el.dataset.route==='settings'&&el.dataset.uiView==='documents')uiViews.documentsScope=state.route==='compare'?'all':'company';uiViews[el.dataset.uiGroup]=el.dataset.uiView;if(el.dataset.route)state.route=el.dataset.route;await render();return}
 if(el.dataset.compareSubgroup){compareState[el.dataset.compareSubgroup+'View']=el.dataset.compareSubview;await render();return}
 if(el.dataset.compareTab){compareState.tab=el.dataset.compareTab;await render();return}
 if(el.dataset.v2){await v2Action(el);return}
 if(el.dataset.route){if(!menus.some(m=>m[0]===el.dataset.route))return;if(state.dirty)await saveReport();state.route=el.dataset.route;await render();return}
 if(el.dataset.evidence){showFilingEvidence(el.dataset.evidence);return}
 if(el.dataset.riskEvidence){showRiskEvidence(el.dataset.riskEvidence);return}
 if(el.dataset.source){await window.CIProgress.run('공시 원문을 불러옵니다.',()=>sourceModal(el.dataset.source));return}
 if(el.dataset.action){await actions[el.dataset.action]?.();return}
 if(el.dataset.openReport){state.report=await api('/api/reports/'+el.dataset.openReport);state.company=state.report.context.company_id;state.route='reports';await api('/api/companies/'+state.company+'/watch',{watched:true});state.dirty=false;await loadCompanies();await render();return}
 if(el.dataset.recordAdd){addRecord(el.dataset.recordAdd);return}
 if(el.dataset.autoCandidate){datasetModal(state.notes.auto_candidates[+el.dataset.autoCandidate].data);return}
 if(el.dataset.note){await noteModal(el.dataset.note);return}
 if(el.dataset.analyseCandidate){datasetModal(candidateDataset(+el.dataset.analyseCandidate));return}
 if(el.dataset.refreshSection){await refreshReport([el.dataset.refreshSection]);return}
 if(el.dataset.sectionCommand){
  if(state.dirty)await saveReport();
  const [key,action]=el.dataset.sectionCommand.split(':');
  const r=state.report;
  state.report=await api(`/api/reports/${r.report_id}/sections/${key}`,{expected_version:r.version,action});
  await render();document.getElementById('report-'+key)?.scrollIntoView({block:'start'});return;
 }
 if(el.dataset.addParagraph){const s=state.report.sections[+el.dataset.addParagraph];s.blocks.push({type:'paragraph',text:'검토 내용을 입력하십시오.',classification:'user_edit',source_ids:[]});s.edited=true;markDirty();await render();return}
 if(el.dataset.removeBlock){const [si,bi]=el.dataset.removeBlock.split(':').map(Number);state.report.sections[si].blocks.splice(bi,1);state.report.sections[si].edited=true;markDirty();await render();return}
 if(el.dataset.chartEdit){const [si,bi]=el.dataset.chartEdit.split(':').map(Number);const b=state.report.sections[si].blocks[bi];showModal('차트 데이터 편집',`<label>차트 제목<input id="chart-title" value="${esc(b.title)}"></label><div class="table-wrap form-line"><table><thead><tr><th>기간</th>${b.series.map((s,j)=>`<th><input class="chart-series-name" value="${esc(s.name)}"></th>`).join('')}</tr></thead><tbody>${b.categories.map((c,i)=>`<tr><td><input class="chart-category" value="${esc(c)}"></td>${b.series.map((s,j)=>`<td><input type="number" step="any" class="chart-value" data-i="${i}" data-j="${j}" value="${s.values[i]===null?'':esc(s.values[i])}"></td>`).join('')}</tr>`).join('')}</tbody></table></div><p class="small muted">표시 단위에 맞는 수치를 입력하십시오. 빈칸은 미확인으로 유지합니다.</p>`,'편집 반영',async()=>{b.title=$('#chart-title').value;b.categories=$$('.chart-category').map(x=>x.value);b.series=b.series.map((s,j)=>({name:$$('.chart-series-name')[j].value,values:$$(`.chart-value[data-j="${j}"]`).map(x=>x.value===''?null:+x.value)}));b.classification='user_edit';state.report.sections[si].edited=true;markDirty();closeModal();await render()});return}
 if(el.dataset.viewProposal){
  if(state.dirty)await saveReport();
  const r=state.report,section=r.sections[+el.dataset.viewProposal],proposal=section.refresh_proposal;
  const result=await api(`/api/reports/${r.report_id}/sections/${section.key}/proposal?expected_version=${r.version}`);
  const details=result.changes.length?table(['항목','현재','재분석','변경'],
   result.changes.map(item=>[item.label,item.before??'—',item.after??'—',item.kind])):'<p class="small">표시할 변경 내용이 없습니다.</p>';
  const truncated=result.total_changes>result.changes.length?`<p class="small muted">전체 ${result.total_changes}건 중 ${result.changes.length}건 표시</p>`:'';
  showModal('재분석 비교 · '+section.title,`<p class="small">현재 ${esc(section.generated_as_of||'기존 기준일')} · 재분석 ${esc(proposal.generated_as_of||r.context.as_of)}</p>`+details+truncated,null);return;
 }
 if(el.dataset.stress){const preset={optimistic:[0,0,0,80],base:[10,2,15,50],pessimistic:[25,5,45,10]}[el.dataset.stress];['sales','margin','dso','refinance'].forEach((k,i)=>$('#stress-'+k).value=preset[i]);return}
 if(el.dataset.watch){await selectSearchCompany(el.dataset.watch);return}
 if(el.dataset.metric){const f=await api(`/api/financials/${state.company}?${qs()}`);const k=el.dataset.metric;showModal(f.labels[k],`<p>${esc(f.formulas[k]||'공시 원문 관측값')}</p><p>현재 값 ${metric(f.values[k],k)}</p>`+table(['기간','범위','값 (원)','기준','원문 위치','출처'],f.facts.filter(x=>x.metric===k).slice(-10).map(x=>[esc(x.fiscal_year+' Q'+x.quarter),esc(x.scope),num(x.value,0),esc(x.basis),esc(x.locator),sourceBtn(x.document_id)]),true)+`<div class="form-line">${f.source_ids.map(sourceBtn).join(' ')}</div>`,null)}
 }catch(err){toast(err.message)}finally{if(el.isConnected)el.disabled=wasDisabled}});
document.addEventListener('input',e=>{const el=e.target;if(el.dataset.edit&&state.report){const si=+el.dataset.si,bi=+el.dataset.bi,b=state.report.sections[si].blocks[bi];const text=el.textContent;if(el.dataset.edit==='paragraph')b.text=text;else if(el.dataset.edit==='header')b.headers[+el.dataset.ci]=text;else if(el.dataset.edit==='cell')b.rows[+el.dataset.ri][+el.dataset.ci]=text;b.classification='user_edit';state.report.sections[si].edited=true;markDirty()}});
document.addEventListener('change',async e=>{try{if(e.target.classList.contains('report-section'))reportSectionCount();
 if(e.target.id==='report-template'){$('#report-section-options').innerHTML=reportSectionOptions();reportSectionCount()}if(e.target.id==='company'){if(state.dirty)await saveReport();rememberCompanyScope();state.company=e.target.value;sessionStorage.setItem('ci-company',state.company);applyCompanyScope();state.report=null;await render()}if(e.target.id==='dataset-select'){state.activeDataset=+e.target.value;await render()}if(e.target.id==='record-cat')$('#record-fields').innerHTML=recordFields(e.target.value);if(e.target.id==='scope')rememberCompanyScope();if(['asof','year','scope','period','quarter','filing-years'].includes(e.target.id))scheduleConditionUpdate()}catch(err){toast(err.message)}});
$('#login-form').addEventListener('submit',async e=>{e.preventDefault();try{await api('/api/auth/login',{password:$('#password').value});$('#password').value='';$('#login').classList.add('hidden');syncAuthControls(state.authRequired,true);window.CIStorageLive?.start();await loadCompanies();await render()}catch(err){$('#login-error').textContent=err.message}});
window.addEventListener('beforeunload',e=>{if(state.dirty){e.preventDefault();e.returnValue=''}});
const todayParts=Object.fromEntries(new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date()).map(p=>[p.type,p.value]));$('#asof').value=`${todayParts.year}-${todayParts.month}-${todayParts.day}`;$('#year').value=+todayParts.year-1;
(async()=>{try{const auth=await api('/api/auth/status');syncAuthControls(auth.required,auth.authenticated);if(auth.required&&!auth.authenticated){$('#login').classList.remove('hidden');return}window.CIStorageLive?.start();await loadCompanies();await render()}catch(e){toast(e.message);const main=$('#main');if(main){main.innerHTML=panel('연결 확인',empty('서버 연결을 확인하지 못했습니다.',e.message,'<button data-action="reload">다시 확인</button>'));main.setAttribute('aria-busy','false')}}})();

document.addEventListener('input',e=>{if(e.target.id==='company-search'){cancelCatalogSearch();const box=$('#company-search-results');if(box)box.innerHTML=''}});
document.addEventListener('keydown',async e=>{if(e.key==='Enter'&&['company-query','company-search'].includes(e.target.id)){e.preventDefault();try{if(e.target.id==='company-query')await actions['search-company']();else await searchCompany()}catch(err){toast(err.message)}}});

function riskObservation(rule){
 const value=rule.observed;
 if(value==null)return '미확인';
 const won=x=>num(x/1e8,2)+'억원';
 if(rule.code==='N07')return value['공시 문구'];
 if(rule.code==='L02'&&typeof value==='object'){
  const diff=value.change_pp==null?'':` · 전년 동기 대비 ${value.change_pp>0?'+':''}${num(value.change_pp,2)}%p`;
  return `유동비율 ${num(value.ratio,2)}% · 유동자산 ${won(value.assets)} / 유동부채 ${won(value.liabilities)} · 장부상 부족액 ${won(value.shortfall)}${diff}`;
 }
 if(rule.code==='C03')return `유동비율 ${num(value['유동비율'],1)}% · ${value['기간']} 영업현금흐름 ${won(value['영업현금흐름'])} · 영업이익 ${won(value['영업이익'])}`;
 if(typeof value==='string')return value;
 if(typeof value==='number'){
  const units={L01:'배',L02:'%',D01:'배',D02:'배',W01:'%p',W02:'%p'};
  return num(value,2)+(units[rule.code]||'');
 }
 if(rule.code==='C01')return value.map(item=>item==null?'미확인':won(item)).join(' → ');
 if(['N01','N02'].includes(rule.code))return `${won(value.previous)} → ${won(value.value)} · 비중 ${num(value.prior_ratio,2)}% → ${num(value.ratio,2)}%`;
 if(['N03','N04'].includes(rule.code))return `12개월 ${won(value.due)} / 전체 ${won(value.total)} (${num(value.ratio*100,1)}%)`;
 if(['N05','N06'].includes(rule.code))return `${value['현금 기준']} ${won(value['현금'])} / 지급액 ${won(value['12개월 지급액'])} (${num(value['비율'],2)}배)`;
 return Object.entries(value).map(([key,item])=>key+' '+(typeof item==='number'?won(item):String(item))).join(' · ');
}

function showRiskEvidence(code){
 const signal=state.risk?.rules.find(item=>item.code===code);
 if(!signal?.evidence?.length)return;
 const entries=Object.fromEntries(signal.evidence.map(cell=>[cell.id,cell]));
 showModal(signal.title,`<p>${esc(signal.criterion)}</p><p>${esc(riskObservation(signal))}</p>`+
  table(['항목','기간','공시 수치·단위','원문 위치','접수번호','출처'],filingEvidenceRows(Object.keys(entries),entries),true),null);
}

function riskAlertPanel(log,coverage){
 const change=entry=>{
  try{return JSON.parse(entry.reason).join(' · ')||'현재 탐지 신호 없음'}catch{return entry.reason}
 };
 const detail=coverage?.total?`<p class="panel-body small muted">주석 판정 ${coverage.evaluated}/${coverage.total}개 · 기본 재무지표 확보율과 별도로 표시합니다.</p>`:'';
 return panel('경보 이력',detail+table(['기록 시각','이전 등급','현재 등급','탐지 신호'],log.map(entry=>[
  entry.created_at.slice(0,10),entry.previous_grade||'첫 판정',entry.grade,change(entry)
 ])));
}

function reportCells(cells){
 return `<details class="filing-trend-values"><summary>공시 표·셀 근거 (${cells.length})</summary>`+
  table(['항목','연도','원문 수치','접수번호','원문 위치','출처'],cells.map(c=>[
   esc(c.label),esc(c.year),esc(c.raw!=null?c.raw+' '+(c.unit||''):c.value!=null?num(c.value,2)+' '+(c.unit||''):'—'),
   esc(c.receipt),esc((c.note_title?c.note_title+' · ':'')+c.locator),sourceBtn(c.document_id)
  ]),true)+'</details>';
}

async function filingBlockDialog(){
 if(state.dirty)await saveReport();
 const report=state.report;
 const available=await api(`/api/reports/${report.report_id}/filing-blocks`);
 if(!available.blocks.length){
  showModal('공시 분석표·차트 추가','<p>보고서의 기업·기간·공개 기준에 맞는 자료를 수집한 뒤 다시 열어 주십시오.</p>',null);
  return;
 }
 const groups=report.sections.map(s=>`<option value="${esc(s.key)}" ${s.key==='financial'?'selected':''}>${esc(s.title)}</option>`).join('');
 const options=available.blocks.map(b=>`<label class="section-option"><input type="checkbox" name="filing-insert" value="${esc(b.key)}">${esc(b.title)}</label>`).join('');
 showModal('공시 분석표·차트 추가',`<label>보고서 항목<select id="filing-insert-section">${groups}</select></label><div class="section-list">${options}</div>`,'선택 항목 삽입',async()=>{
  const keys=$$('input[name="filing-insert"]:checked').map(item=>item.value);
  if(!keys.length)throw Error('표 또는 차트를 하나 이상 선택하십시오.');
  state.report=await api(`/api/reports/${report.report_id}/filing-blocks`,{keys,section_key:$('#filing-insert-section').value,expected_version:available.version});
  closeModal();await render();toast('공시 분석과 원문 근거를 보고서에 저장했습니다.');
 });
}

async function storagePanel(){
 const storage=await api('/api/workspace/storage').catch(()=>({mode:'unknown'}));
 const active=storage.mode==='active';
 const reasons={configuration:'연결 주소와 토큰 설정을 확인하세요.',authorization:'Turso 토큰과 접근 권한을 확인하세요.',connection:'Turso에 연결할 수 없습니다.',quota:'Turso 사용 한도를 확인하세요.',sql:'Turso에서 저장 요청을 처리하지 못했습니다.',integrity:'저장본 검증을 통과하지 못했습니다.',conflict:'서로 다른 저장본이 감지되어 덮어쓰기를 중단했습니다.',size:'저장본이 512MB를 초과했습니다.',busy:'자료 갱신이 진행 중입니다.',local:'서버 내부 저장소를 확인하세요.'};
 const label=storage.mode==='local'?'서버 임시 저장':storage.mode==='unknown'?'확인 불가':!active?'자동 저장 중단':storage.syncing?'저장 중':storage.error?'저장 지연':storage.last_saved?'자동 저장 사용 중':'첫 저장 대기';
 const saved=storage.last_saved?new Date(storage.last_saved).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})+' (한국 시간)':'확인된 저장본 없음';
 const note=active?'변경 사항을 약 '+storage.interval+'초 간격으로 확인합니다. 저장이 끝나기 전에 서버가 종료되면 최근 변경 사항은 유실될 수 있습니다.':'자료 보존을 위해 아래에서 백업 파일을 내려받으세요.';
 return panel('Turso 자동 저장',`<div class="panel-body">
  ${badge(label,active&&!storage.error&&storage.last_saved?'green':'amber')}
  <p>마지막 저장 · ${esc(saved)}${storage.restored?' · 서버 시작 시 복구 완료':''}</p>
  <p class="small">${esc(reasons[storage.error]||'')} ${esc(note)}</p>
  <div class="backup-controls">${active?'<button data-action="storage-sync">지금 저장</button>':''}<button data-action="storage-check">상태 확인</button></div>
 </div>`);
}

function workspaceBackupPanel(){
 return panel('작업공간 백업·복원',`<div class="panel-body">
  <p class="small">공시, 주석, 보고서, 위험평가와 경보 이력을 파일로 보관합니다.</p>
  <div class="backup-controls">
   <label>시작 연도<input id="backup-start" type="number" min="1990" max="2100" value="${Math.max(1990,ctx().year-4)}"></label>
   <label>종료 연도<input id="backup-end" type="number" min="1990" max="2100" value="${ctx().year}"></label>
   <button data-action="workspace-subset">선택 기업 백업</button>
   <button data-action="workspace-all">전체 백업</button>
   <button data-action="workspace-restore">백업 복원</button>
  </div>
 </div>`);
}

async function downloadWorkspaceBackup(selected){
 const start_year=Number($('#backup-start').value),end_year=Number($('#backup-end').value);
 if(selected&&(!start_year||!end_year||start_year>end_year||start_year<1990||end_year>2100)){
  throw Error('백업할 시작 연도와 종료 연도를 확인하십시오.');
 }
 const query=selected?'?'+new URLSearchParams({company_id:state.company,start_year,end_year}):'';
 const response=await fetch('/api/workspace/backup'+query);
 if(!response.ok){
  const error=await response.json().catch(()=>null);
  throw Error(error?.detail||'백업 요청을 확인하십시오.');
 }
 const download=document.createElement('a');
 download.href=URL.createObjectURL(await response.blob());
 download.download=`ci-studio-${selected?companyName()+'-'+start_year+'-'+end_year:'전체'}.ci-backup.gz`;
 download.click();
 setTimeout(()=>URL.revokeObjectURL(download.href),1000);
}

function workspaceRestoreDialog(){
 showModal('작업공간 복원','<p>ARGUS 또는 이전 CI Studio에서 내려받은 8MB 이하의 백업 파일을 선택하십시오. 복원된 보고서는 기존 보고서와 별도로 열립니다.</p><label>파일<input id="workspace-backup-file" type="file" accept=".gz,application/gzip"></label>','복원',async()=>{
  const file=$('#workspace-backup-file').files[0];
  if(!file||file.size>8e6)throw Error('8MB 이하의 백업 파일을 선택하십시오.');
  const response=await fetch('/api/workspace/restore',{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});
  const data=await response.json();
  if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'백업 복원 요청을 확인하십시오.');
  closeModal();await loadCompanies();await render();
  toast(data.status==='already_restored'?'이미 복원한 백업입니다.':`복원 완료 · 공시 ${data.counts.documents}건 · 보고서 ${data.counts.reports}건 · 경보 ${data.counts.alerts||0}건 추가`);
 });
}

function riskReplayDialog(){
 showModal('검증 표본 평가',`<label>평가 방법<select id="risk-replay-mode"><option value="replay">공시 기준일 재평가</option><option value="grades">등록된 등급 집계</option></select></label>
  <p class="small muted">재평가 표본에는 company_id, as_of, followup_until을 기입합니다. 사건 미발생을 검토한 표본에는 confirmed_no_event를 true로 지정합니다.</p>
  <label>표본 파일<input id="backtest-file" type="file" accept=".json"></label><div id="backtest-results"></div>`,'표본 평가',async()=>{
  const file=$('#backtest-file').files[0];
  if(!file)throw Error('검증 표본 파일을 선택하십시오.');
  const raw=JSON.parse(await file.text());
  const replay=$('#risk-replay-mode').value==='replay';
  const r=await window.CIProgress.run('과거 기준일의 공시를 평가합니다.',()=>
   api(replay?'/api/backtest/replay':'/api/backtest',replay?{scope:ctx().scope,samples:raw.samples||raw}:raw));
  const rows=r.details.map(item=>[esc(item.company_id),esc(item.as_of),esc(item.grade||'—'),
   item.event_source_id?sourceBtn(item.event_source_id):esc(item.event_date||'—'),
   esc(item.excluded||(item.alert?'경보 발생':'경보 없음')),
   esc(item.note_alert==null?'판정 자료 없음':item.note_alert?(item.note_signal_codes||[]).join(', ')||'탐지':'미탐지')]);
  const percent=value=>value==null?'표본 부족':num(value*100,1)+'%';
  const metrics=[['종합등급 경계·심각',r.aggregate_grade],['개별 주석 위험신호',r.note_alerts]].map(([label,item])=>[
   label,item.eligible,percent(item.recall),percent(item.false_positive_rate),item.lead_days.length?item.lead_days.join(', ')+'일':'—']);
  $('#backtest-results').innerHTML=`<p class="small">${esc(r.method||r.note)}</p>`+
   table(['평가 기준','표본','탐지율','오경보율','사건까지 기간'],metrics)+
   table(['기업','공개 기준일','위험등급','사건 근거','등급 판정','주석 판정'],rows,true);

 });
}

let conditionsTimer;
function scheduleConditionUpdate(){
 clearTimeout(conditionsTimer);
 if(!state.company&&state.route!=='compare')return;
 if(!$('#year').value||!$('#asof').value||Number($('#year').value)<2015||Number($('#year').value)>2100)return;
 conditionsTimer=setTimeout(async()=>{try{if(state.dirty)await saveReport();await render()}catch(error){toast(error.message)}},180);
}
function updateQuarterInput(){
 $('#quarter').disabled=$('#period').value==='annual';
}
$('#period').addEventListener('change',updateQuarterInput);
updateQuarterInput();

const filingYearsControl=$('#filing-years');
const savedFilingYears=sessionStorage.getItem('ci-filing-years');
if([...filingYearsControl.options].some(option=>option.value===savedFilingYears)){
 filingYearsControl.value=savedFilingYears;
}
filingYearsControl.addEventListener('change',()=>{
 sessionStorage.setItem('ci-filing-years',filingYearsControl.value);
});

