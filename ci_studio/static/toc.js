/* An in-page navigator; observes only rendered content and makes no requests. */
(()=>{
 const main=document.getElementById('main'),rail=document.getElementById('page-toc'),layout=document.getElementById('analysis-layout');
 if(!main||!rail||!layout)return;
 const list=rail.querySelector('.page-toc-list'),toggle=rail.querySelector('.page-toc-toggle');
 const headings='.panel-header h2,.v2-card-head h3,.deep-case > h3,.panel-body > h3,.filing-finding > summary';
 let entries=[],active=null,serial=0,scheduled=false,scrollScheduled=false;
 const ids=new WeakMap();
 const labelOf=heading=>String(heading.querySelector('.finding-title')?.textContent||heading.textContent||'').replace(/\s+/g,' ').trim();
 function visible(heading){
  if(heading.closest('[hidden],.hidden,.argus-inline-loading,.v2-hidden'))return false;
  const details=heading.closest('details:not([open])');
  if(details&&heading.parentElement!==details)return false;
  return Boolean(heading.getClientRects().length);
 }
 function setActive(id){
  if(active===id)return;
  active=id;
  for(const item of entries){
   if(item.id===id)item.link?.setAttribute('aria-current','location');
   else item.link?.removeAttribute('aria-current');
  }
 }
 function updatePosition(){
  scrollScheduled=false;
  if(!entries.length)return;
  let nearest=null,best=-Infinity;
  for(const entry of entries){
   const top=entry.heading.getBoundingClientRect().top;
   if(top<=110&&(top>best+2||Math.abs(top-best)<=2&&entry.id===active)){nearest=entry;best=top}
  }
  if(nearest)setActive(nearest.id);else setActive(entries[0].id);
 }
 function schedulePosition(){
  if(scrollScheduled)return;scrollScheduled=true;requestAnimationFrame(updatePosition);
 }
 function setOpen(open){rail.dataset.open=String(Boolean(open));toggle.setAttribute('aria-expanded',String(Boolean(open)))}
 function navigate(entry){
  if(!entry.heading.isConnected)return;
  // A summary is a useful navigation target even when its details are closed.
  if(entry.heading.tagName==='SUMMARY'&&entry.heading.parentElement.tagName==='DETAILS')entry.heading.parentElement.open=true;
  const reduced=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  entry.heading.scrollIntoView({behavior:reduced?'auto':'smooth',block:'start'});
  setActive(entry.id);
  setOpen(false);
 }
 function rebuild(){
  scheduled=false;
  const next=main.getAttribute('aria-busy')==='true'?[]:[...main.querySelectorAll(headings)].filter(visible).map(heading=>{
   const label=labelOf(heading);if(!label)return null;
   let id=ids.get(heading);
   if(!id){id='argos-section-'+(++serial);ids.set(heading,id)}
   if(!heading.id)heading.id=id;else id=heading.id;
   return {heading,id,label,level:heading.tagName==='H2'?1:2};
  }).filter(Boolean);
  // One section does not require a separate index. Hide the entire rail on
  // loading/login/empty screens so charts retain their normal width.
  const show=next.length>=2;
  rail.hidden=!show;layout.dataset.tocActive=String(show);
  if(!show){entries=[];list.replaceChildren();setOpen(false);active=null;return}
  if(next.length===entries.length&&next.every((e,i)=>e.heading===entries[i].heading&&e.label===entries[i].label)){
   schedulePosition();return;
  }
  const priorScroll=next.some(n=>entries.some(e=>e.heading===n.heading))?list.scrollTop:0,previousActive=active;
  entries=next;
  for(const item of entries){
   const link=document.createElement('a');link.href='#'+item.id;link.textContent=item.label;link.title=item.label;link.dataset.tocLevel=String(item.level);
   link.addEventListener('click',event=>{event.preventDefault();navigate(item)});
   item.link=link;
   if(item.id===previousActive)link.setAttribute('aria-current','location');
  }
  list.replaceChildren(...entries.map(e=>e.link));list.scrollTop=priorScroll;
  active=entries.some(e=>e.id===previousActive)?previousActive:null;
  updatePosition();
 }
 function schedule(){if(scheduled)return;scheduled=true;requestAnimationFrame(rebuild)}
 toggle.addEventListener('click',()=>setOpen(rail.dataset.open!=='true'));
 rail.addEventListener('keydown',event=>{if(event.key==='Escape'){setOpen(false);toggle.focus()}});
 window.addEventListener('scroll',schedulePosition,{passive:true});
 window.addEventListener('resize',schedule,{passive:true});
 new MutationObserver(schedule).observe(main,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['aria-busy','open','hidden','class']});
 schedule();
})();
