'use strict';
// The selected company is auto-prepared on entry; comparison companies remain opt-in.
const patentPeersByCompany=new Map();
function patentPeerIds(){
 const known=new Set((state.companies||[]).map(c=>c.id));
 return (patentPeersByCompany.get(state.company)||[]).filter(id=>known.has(id)&&id!==state.company).slice(0,4);
}
function patentCount(company,value){
 if(value==null||(!company.complete&&value===0))return '미확인';
 return (company.complete?'':'≥ ')+num(value,0)+'건';
}
function patentStatus(c){
 return !c.has_snapshot?(c.last_error?'수집·검증 실패':'미수집·재확인 필요'):c.aliases_changed?'별칭 변경 · 수집 필요':c.complete?'조회 완료':'부분 조회';
}
function patentPeerPanel(data){
 const selected=new Set(patentPeerIds()),companies=(state.companies||[]).filter(c=>c.id!==state.company);
 const targets=[data.company,...(data.peers||[])];
 const controls=companies.length?'<details><summary>비교기업 선택 ('+selected.size+'/4)</summary><div class="compare-company-list">'+companies.map(c=>'<label class="compare-company"><input type="checkbox" name="patent-peer" value="'+esc(c.id)+'" '+(selected.has(c.id)?'checked':'')+'>'+esc(c.name)+'</label>').join('')+'</div><button class="primary" data-v2="patent-peers">비교기업 적용</button></details>':'';
 return panel('수집 대상',controls+table(['기업','조회 상태','확인 특허','수집'],targets.map(c=>[esc(c.name),badge(patentStatus(c),c.complete?'green':'amber'),esc(patentCount(c,c.known_count)),'<button data-v2="patent-collect" data-value="'+esc(c.id)+'" '+(data.configured?'':'disabled')+'>수집</button>']),true));
}
function patentHeatmap(data){
 const companies=[data.company,...(data.peers||[])],cats=[...(data.rules||[]).map(r=>r.name),'미분류'];
 const rows=cats.map(k=>[esc(k),...companies.map(c=>{
  const n=c.categories?.[k];if(n==null)return '—';
  const pct=c.complete&&c.known_count>0?n/c.known_count*100:null;
  return pct==null?esc(patentCount(c,n)):'<span style="display:block;padding:5px;background:rgba(44,113,213,'+Math.min(.62,.06+pct*.0056).toFixed(3)+');border-radius:4px">'+esc(num(n,0)+'건 · '+num(pct,1)+'%')+'</span>';
 })]);
 return panel('기술 포트폴리오 비교',table(['기술 분야',...companies.map(c=>c.name)],rows,true)+'<p class="small muted">출원번호 중복 제거 후 제목·초록 키워드로 분류합니다. 복수 기술에 해당할 수 있어 분야별 비중의 합은 100%를 초과할 수 있습니다. 부분 조회는 비중을 산출하지 않습니다.</p>');
}
function patentDocumentCards(c){
 if(!c.rows?.length)return empty('표시할 공개 특허 미확인','수집 범위 및 공개 기준일을 확인하십시오.');
 return uiSearchList('patents','발명명칭 · 출원번호 · 기술 키워드 검색',c.rows.map(r=>({...r,search:[r.title,r.application_number,r.applicant,r.abstract,...r.ipc,...Object.keys(r.matches),...Object.values(r.matches).flat()].join(' ')})),r=>
  '<details class="ui-record-card"><summary><strong>'+esc(r.title||'발명명칭 미확인')+'</strong><small>'+esc(r.filed||'출원일 미확인')+' · '+esc(r.status||'상태 미확인')+' · '+esc(r.application_number)+'</small></summary><div class="panel-body"><p class="small">출원인 '+esc(r.applicant)+' · 공개일 '+esc(r.published||'미확인')+' · 공고일 '+esc(r.announced||'미확인')+'</p>'+
  '<div class="chip-row">'+(Object.keys(r.matches).length?Object.keys(r.matches).map(k=>badge(k,'green')).join(''):badge('미분류'))+'</div>'+
  '<p>'+esc(r.abstract||'초록 미제공')+'</p><p class="small muted">IPC '+esc(r.ipc.join(' · ')||'미확인')+' · 등록일 '+esc(r.registered||'미확인')+'</p>'+
  (Object.keys(r.matches).length?'<p class="small">분류 근거: '+esc(Object.entries(r.matches).map(([k,v])=>k+' ('+v.join(', ')+')').join(' / '))+'</p>':'')+'</div></details>',20)+
  (c.omitted?'<p class="small muted">최근 '+c.display_limit+'건을 표시합니다. 전체 확인건수에는 표시되지 않은 '+c.omitted+'건도 포함됩니다.</p>':'');
}
function patentPanel(data,tab='기술 개요'){
 if(data.demo)return panel('기술 동향',empty('가상 자료에서는 특허 API를 조회하지 않습니다.',''));
 const c=data.company,period=data.start_year+'~'+data.year+'년 출원 · '+data.as_of+' 공개 기준';
 const action='<button class="primary" data-v2="patent-collect" data-value="'+esc(c.id)+'" '+(data.configured?'':'disabled')+'>'+(c.has_snapshot?'특허 다시 수집':'특허 수집')+'</button>';
 const note='국내 공개·등록공보에서 출원인이 일치한 특허만 집계합니다. 동명 법인 가능성, 미공개 출원과 공개 시차가 있어 실제 출원 전량·기술력·양산 여부를 확정하지 않습니다.';
 const info='<p class="small muted">'+esc(period)+' · '+esc(patentStatus(c))+'</p>'+
  (!data.configured?'<p role="status">KIPRIS 키 미설정</p>':'')+
  (!c.complete&&c.has_snapshot?'<p class="small muted">부분 조회: 확인 건수는 하한이며 연도별 0건이나 기술 변화 없음으로 판정하지 않습니다.</p>':'')+
  (c.last_error?'<p role="status">'+esc((c.has_snapshot?'기존 자료 유지 · ':'')+c.last_error)+'</p>':'');
 const basis='<p class="small muted">'+esc(note)+'</p>'+
  (c.unknown_public_date?'<p class="small muted">공개일 미확인 '+esc(c.unknown_public_date)+'건은 기간 집계에서 제외했습니다.</p>':'')+
  '<p class="small muted">출원인 검색: '+esc(c.names.join(' / '))+'</p>'+
  (c.query_totals&&Object.keys(c.query_totals).length?'<p class="small muted">API 응답 전체건수(검색어별 중복 가능): '+esc(Object.entries(c.query_totals).map(([k,n])=>k+' '+num(n,0)+'건').join(' / '))+' · 실제 처리 원시 행 '+esc(c.raw_count??'미확인')+'건</p>':'');
 if(tab==='기술 분야·비교')return patentPeerPanel(data)+patentHeatmap(data);
 if(tab==='특허 목록')return panel('공개 특허 목록', '<div class="panel-body">'+info+patentDocumentCards(c)+'</div>',action);
 let html=info;
 const latest=c.annual.at(-1);
 html+=uiMetrics([['확인된 특허',patentCount(c,c.known_count),period],['관련 기술 특허',patentCount(c,c.related_count),'설정된 기술 키워드 일치'],['최근 선택 출원연도',patentCount(c,latest?.known),String(latest?.year||data.year)+'년 공개 확인 출원'],['조회 상태',patentStatus(c),c.collected_at||'수집 전']]);
 if(c.has_snapshot){
  const labels=c.annual.map(r=>String(r.year));
  html+='<div class="v2-grid">'+v2Card('공개 확인 출원 추이',labels,[{name:'확인 출원',unit:'건',values:c.annual.map(r=>r.known)},{name:'관련 기술',unit:'건',values:c.annual.map(r=>r.related)}],'bar','출원연도별 공개 확인 건수. 최신 연도는 공개 시차로 감소해 보일 수 있습니다.')+
  v2Card('해당 출원 중 등록 이력',labels,[{name:'선택 공개 기준일까지 등록',unit:'건',values:c.annual.map(r=>r.registered)}],'bar','출원연도를 기준으로 해당 집합의 등록 이력을 보여줍니다. 등록연도 전체 건수 또는 현재 유효권리 수는 아닙니다.')+'</div>';
  const statusRows=Object.entries(c.statuses||{}).sort((a,b)=>b[1]-a[1]);
  html+='<div class="v2-grid">'+v2Card('조회 시점의 권리 상태',statusRows.map(([k])=>k),[{name:'확인 건수',unit:'건',values:statusRows.map(([,v])=>v)}],'bar','기관 조회 시점 원문 상태이며 과거 특정 시점의 권리 유효성을 복원한 자료가 아닙니다. 부분 조회 건수는 하한입니다.')+'</div>';
 }
 if(c.ipc_top?.length)html+='<div class="v2-grid">'+v2Card('주요 기술 분야 (IPC)',c.ipc_top.map(r=>r.code),[{name:'확인 출원',unit:'건',values:c.ipc_top.map(r=>r.count)}],'bar',(c.complete?'공개 확인 집합':'부분 조회 표본 · 전체 구성비 아님')+' · 분류 확인 '+c.ipc_covered+'건 · 출원당 대표 IPC 1개')+'</div>';
 if(data.rd_cost?.some(r=>r.value!=null))html+='<div class="v2-grid">'+v2Card('저장된 공시 연구개발비',data.rd_cost.map(r=>String(r.year)),[{name:'연구개발비 '+(data.rd_scope==='CFS'?'연결':'별도'),unit:'억원',values:data.rd_cost.map(r=>r.value==null?null:r.value/1e8)}],'line','기존 저장 재무자료만 사용합니다. 특허 출원과 비용의 인과관계를 의미하지 않습니다.')+'</div>';
 html+=uiDeferred('수집 범위 및 분류 기준','<div class="panel-body">'+basis+action+'</div>');
 return html;
}
async function patentPage(tab){
 const c=v2Context(),q=new URLSearchParams({as_of:c.as_of,year:c.year,start_year:c.start_year,scope:c.scope,demo:c.demo});
 patentPeerIds().forEach(id=>q.append('peer_ids',id));
 return patentPanel(await uiRead('/api/v2/patents/'+encodeURIComponent(c.company_id)+'?'+q),tab);
}
async function patentSettingsPanel(){
 const q=new URLSearchParams({demo:state.demo,...(state.company?{company_id:state.company}:{})}),d=await api('/api/v2/patents/config?'+q);
 const rules=d.rules.map(r=>r.name+' | '+r.keywords.join(', ')).join('\n');
 return panel('기술 분류 설정','<div class="panel-body"><p class="small muted">재원산업 관심 기술에 맞게 기술분류·키워드를 수정하십시오. 모든 비교기업에 동일한 규칙을 적용합니다.</p><label>분류명 | 키워드 (한 줄당 한 분야)<textarea id="patent-rules" rows="10">'+esc(rules)+'</textarea></label><button class="primary" data-action="patent-save-rules">분류 저장</button></div>')+
 (state.company&&!state.demo?panel('현재 기업 출원인 별칭','<div class="panel-body"><p class="small muted">실제 변경 전 상호·영문명만 입력하십시오. 계열사를 포함하면 안 됩니다. 최대 3개 별칭.</p><label>출원인 별칭 (한 줄에 하나)<textarea id="patent-aliases" rows="4">'+esc(d.aliases.join('\n'))+'</textarea></label><button class="primary" data-action="patent-save-aliases">별칭 저장</button></div>'):'');
}
async function patentSaveRules(){
 const lines=$('#patent-rules').value.split('\n').map(x=>x.trim()).filter(Boolean);
 const rules=lines.map(line=>{const i=line.indexOf('|');if(i<1)throw Error('각 줄에 분류명과 | 구분자가 필요합니다.');return {name:line.slice(0,i).trim(),keywords:line.slice(i+1).split(',').map(s=>s.trim()).filter(Boolean)}});
 await api('/api/v2/patents/rules',{rules},'PUT');toast('기술분류 설정 저장 완료');await render();
}
async function patentSaveAliases(){
 const aliases=$('#patent-aliases').value.split('\n').map(x=>x.trim()).filter(Boolean);
 await api('/api/v2/patents/aliases/'+encodeURIComponent(state.company),{aliases},'PUT');toast('출원인 별칭 저장 완료 · 기술 동향에서 자동 확인합니다.');await render();
}
