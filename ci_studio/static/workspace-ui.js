'use strict';
// Short-lived, bounded session snapshots. Keys include the complete request and
// server generation; a write, refresh, logout or server replacement invalidates.
const uiSnapshots=new Map();
let uiEpoch=0;
function uiInvalidate(){uiEpoch++;uiSnapshots.clear()}
function uiRead(path){
 const key=(state.serverGeneration||'unknown')+'|'+path,entry=uiSnapshots.get(key);
 if(entry&&(entry.pending||Date.now()-entry.at<45000))return entry.promise;
 if(entry)uiSnapshots.delete(key);
 const epoch=uiEpoch,record={pending:true,at:0};
 record.promise=api(path).then(value=>{
  if(epoch===uiEpoch&&uiSnapshots.get(key)===record){record.pending=false;record.at=Date.now()}
  return value;
 },error=>{if(uiSnapshots.get(key)===record)uiSnapshots.delete(key);throw error});
 uiSnapshots.set(key,record);
 while(uiSnapshots.size>8)uiSnapshots.delete(uiSnapshots.keys().next().value);
 return record.promise;
}
const uiViews={risk:'overview',settings:'collection',reports:'create',documentsScope:'company'};
function uiTabs(group,items,active){
 return '<nav class="v2-tabs ui-section-tabs" aria-label="보기 선택">'+items.map(([k,label])=>'<button data-ui-group="'+esc(group)+'" data-ui-view="'+esc(k)+'" class="'+(k===active?'selected':'')+'" aria-pressed="'+(k===active)+'">'+esc(label)+'</button>').join('')+'</nav>';
}
function uiMetrics(metrics){return '<div class="ui-metrics">'+metrics.map(([label,value,sub=''])=>'<article><span>'+esc(label)+'</span><strong>'+esc(value??'미확인')+'</strong>'+(sub?'<small>'+esc(sub)+'</small>':'')+'</article>').join('')+'</div>'}
function uiPeriodCaption(date,label='공시 기준일'){return '<div class="ui-period-caption"><span>'+esc(label)+'</span><strong>'+esc(date||'미확인')+'</strong></div>'}
function uiDeferred(title,body){return '<details class="panel ui-secondary"><summary>'+esc(title)+'</summary>'+body+'</details>'}
function uiSearchList(id,placeholder,items,renderer,limit=30){
 return '<div class="ui-list" data-ui-list="'+esc(id)+'"><div class="ui-list-actions"><input type="search" data-ui-search aria-label="'+esc(placeholder)+'" placeholder="'+esc(placeholder)+'"><span data-ui-count>'+items.length+'건</span></div><div class="ui-list-items">'+items.map((item,i)=>'<div data-ui-row data-search="'+esc(item.search||'')+'" '+(i>=limit?'hidden':'')+'>'+renderer(item,i)+'</div>').join('')+'</div>'+(items.length>limit?'<button data-ui-more>더 보기</button>':'')+'</div>';
}
function uiFilterList(list,more=false){
 const input=list.querySelector('[data-ui-search]'),q=input.value.trim().toLowerCase(),rows=[...list.querySelectorAll('[data-ui-row]')];
 let limit=more?Number(list.dataset.limit||30)+30:30;list.dataset.limit=limit;
 let count=0;for(const row of rows){const match=row.dataset.search.toLowerCase().includes(q);row.hidden=!match||++count>limit}
 list.querySelector('[data-ui-count]').textContent=count+'건';
 const b=list.querySelector('[data-ui-more]');if(b)b.hidden=count<=limit;
}
// Evidence presentation: actual source IDs remain in the DOM and available
// in a deduplicated, section-specific list. Settings keeps the full library.
function uiInlineSources(){try{return localStorage.getItem('argus-inline-sources')==='true'}catch{return false}}
function uiSourcesPreference(){
 return '<label class="ui-preference"><input type="checkbox" id="ui-inline-sources" '+(uiInlineSources()?'checked':'')+'><span><strong>분석 화면에 개별 원문 링크 표시</strong><small>기본값은 통합 근거 목록으로 표시합니다. 원문과 세부 검증 기능은 유지됩니다.</small></span></label>';
}
const UI_EVIDENCE_ATTRS=['data-source','data-evidence','data-risk-evidence','data-filing-proof'];
const UI_EVIDENCE_SELECTOR=UI_EVIDENCE_ATTRS.map(a=>'button['+a+']').join(',');
let uiEvidenceObserver=null,uiEvidenceScheduled=false;
function uiEvidenceSetup(main){
 if(!main?.querySelectorAll)return;
 uiEvidenceObserver?.disconnect();
 const wasOpen=main.querySelector('.ui-evidence-hub')?.open;
 main.querySelector('.ui-evidence-hub')?.remove();
 main.classList.toggle('ui-compact-evidence',!uiInlineSources()&&state.route!=='settings');
 const sources=new Map(),proofs=new Map();
 for(const button of main.querySelectorAll(UI_EVIDENCE_SELECTOR)){
  const attr=UI_EVIDENCE_ATTRS.find(a=>button.hasAttribute(a)),id=button.getAttribute(attr);
  if(!id||id==='undefined'||id==='null'||attr==='data-source'&&!/^\d+$/.test(id))continue;
  const section=button.closest('section,details')?.querySelector('h2,h3,summary')?.textContent.trim()||'공시 근거';
  const row=button.closest('tr')?.cells?.[0]?.textContent.trim();
  const label=[section,row].filter(Boolean).join(' · ');
  const map=attr==='data-source'?sources:proofs,key=attr==='data-source'?id:attr+':'+id;
  if(!map.has(key))map.set(key,{id,attr,labels:new Set()});map.get(key).labels.add(label);
 }
 for(const t of main.querySelectorAll('table')){
  const headers=[...t.querySelectorAll('thead th')];
  headers.forEach((h,i)=>{
   if(!/^(공시 )?근거$|^원문$|^출처$/.test(h.textContent.trim()))return;
   const cells=[...t.querySelectorAll('tbody tr')].map(r=>r.cells[i]).filter(Boolean);
   if(cells.length&&cells.every(c=>!c.textContent.trim()||c.textContent.trim()==='—'||(c.querySelector(UI_EVIDENCE_SELECTOR)&&!c.querySelector('details,a')&&[...c.childNodes].every(n=>n.nodeType===1?n.matches(UI_EVIDENCE_SELECTOR+',br'):!n.textContent.trim())))){
    h.classList.add('ui-source-column');cells.forEach(c=>c.classList.add('ui-source-column'));
   }
  });
 }
 if((sources.size||proofs.size)&&state.route!=='settings'){
  const rows=[...sources.values(),...proofs.values()].map(r=>({...r,labels:[...r.labels],search:r.id+' '+[...r.labels].join(' ')}));
  const hub=document.createElement('details');hub.className='panel ui-evidence-hub';hub.open=!!wasOpen;
  hub.innerHTML='<summary>이 화면의 공시 근거 <span>'+sources.size+'개 문서'+(proofs.size?' · '+proofs.size+'개 세부 근거':'')+'</span></summary><div class="panel-body">'+uiSearchList('evidence','문서 ID 또는 분석 항목 검색',rows,r=>'<div class="ui-doc-row"><div><strong data-ui-evidence-title="'+(r.attr==='data-source'?esc(r.id):'')+'">'+esc(r.attr==='data-source'?'공시 문서 '+r.id:r.labels[0]||'세부 산출 근거')+'</strong><small>'+esc(r.labels.slice(0,3).join(' · ')+(r.labels.length>3?' 외 '+(r.labels.length-3)+'개 항목':''))+'</small></div>'+(r.attr==='data-source'?sourceBtn(r.id):'<button class="textlink" '+r.attr+'="'+esc(r.id)+'">근거 보기</button>')+'</div>')+'<div class="ui-actions"><button data-ui-group="settings" data-ui-view="documents" data-route="settings">전체 자료 관리</button></div></div>';
  const anchor=main.querySelector('.v2-tabs,.analysis-tabs,.ui-section-tabs');
  if(anchor)anchor.insertAdjacentElement('afterend',hub);else main.querySelector('.heading')?.insertAdjacentElement('afterend',hub);
  // Metadata is fetched only if the user opens the source hub.
  const enrich=async()=>{
   if(!hub.open||hub.dataset.enriched||!hub.isConnected)return;
   hub.dataset.enriched='pending';
   try{
    const query=state.route==='compare'?qs():qs({company_id:state.company});
    const docs=await uiRead('/api/documents?'+query);
    if(!hub.isConnected)return;
    const titles=new Map(docs.map(d=>[String(d.id),d.title]));
    hub.querySelectorAll('[data-ui-evidence-title]').forEach(el=>{
      const title=titles.get(el.dataset.uiEvidenceTitle);if(title){el.textContent=title;const row=el.closest('[data-ui-row]');if(row)row.dataset.search+=' '+title}
    });
    hub.dataset.enriched='true';
   }catch{delete hub.dataset.enriched}
  };
  hub.addEventListener('toggle',enrich);if(wasOpen)enrich();
 }
 // Period switches, note search or chart filters may replace source buttons
 // locally. Refresh the list without rerendering the analysis or looping.
 if(typeof MutationObserver==='function'){
  uiEvidenceObserver=new MutationObserver(records=>{
   if(uiEvidenceScheduled||!records.some(r=>!r.target.closest?.('.ui-evidence-hub')&&[...r.addedNodes,...r.removedNodes].some(n=>n.nodeType===1&&(n.matches?.(UI_EVIDENCE_SELECTOR)||n.querySelector?.(UI_EVIDENCE_SELECTOR)))))return;
   uiEvidenceScheduled=true;queueMicrotask(()=>{uiEvidenceScheduled=false;uiEvidenceSetup(main)});
  });
  uiEvidenceObserver.observe(main,{childList:true,subtree:true});
 }
}
function uiDocumentLibrary(docs){
 const rows=[...docs].sort((a,b)=>String(b.published_at).localeCompare(String(a.published_at))).map(d=>({...d,company:state.companies?.find(c=>c.id===d.company_id)?.name||d.company_id||'',search:[d.title,d.provider,d.source_type,d.reference_date,d.scope,state.companies?.find(c=>c.id===d.company_id)?.name].join(' ')}));
 return panel('등록 문서와 출처',rows.length?'<div class="panel-body">'+uiSearchList('documents','문서명 · 공시기관 · 기준일 검색',rows,d=>'<div class="ui-doc-row"><div><strong>'+esc(d.title)+'</strong><small>'+esc([d.company,d.provider,d.source_type,d.reference_date,d.scope].filter(Boolean).join(' · '))+'</small></div>'+sourceBtn(d.id)+'</div>')+'</div>':empty('저장된 문서 없음',''));
}
function uiReportLibrary(list){
 const rows=[...list].sort((a,b)=>String(b.created_at).localeCompare(String(a.created_at))).map(r=>({...r,search:r.title+' '+r.created_at}));
 return panel('저장된 보고서',rows.length?'<div class="panel-body">'+uiSearchList('reports','보고서명 검색',rows,r=>'<div class="ui-doc-row"><div><strong>'+esc(r.title)+'</strong><small>'+esc(r.created_at.slice(0,10))+' · v'+esc(r.version)+'</small></div><button data-open-report="'+esc(r.id)+'">열기</button></div>')+'</div>':empty('저장된 보고서가 없습니다.',''));
}
if(typeof document!=='undefined'){
 document.addEventListener('input',e=>{if(e.target.matches('[data-ui-search]'))uiFilterList(e.target.closest('[data-ui-list]'))});
 document.addEventListener('change',e=>{if(e.target.id==='ui-inline-sources'){localStorage.setItem('argus-inline-sources',String(e.target.checked));uiEvidenceSetup(document.querySelector('#main'))}});
}
