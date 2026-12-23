'use strict';
// All rendered charts share the same keyboard-accessible fullscreen inspection view.
(()=>{
 const selector='svg.chart,.heatmap';
 const dialog=document.createElement('dialog');
 dialog.id='chart-zoom';dialog.className='chart-zoom-dialog';dialog.setAttribute('aria-labelledby','chart-zoom-title');
 const header=document.createElement('header'),title=document.createElement('h2'),close=document.createElement('button'),body=document.createElement('div');
 title.id='chart-zoom-title';close.type='button';close.textContent='닫기';close.setAttribute('aria-label','확대 차트 닫기');
 body.className='chart-zoom-body';header.append(title,close);dialog.append(header,body);document.body.append(dialog);
 let origin=null;
 function inspect(chart){
  if(!chart||dialog.contains(chart))return;
  origin=chart;
  const container=chart.closest('.v2-card,.panel');
  const label=chart.getAttribute('aria-label')||container?.querySelector('h2,h3')?.textContent||'차트';
  title.textContent=label;
  body.replaceChildren();
  const copy=chart.cloneNode(true);
  copy.removeAttribute('tabindex');copy.removeAttribute('data-chart-zoom');copy.removeAttribute('aria-description');
  body.append(copy);
  const legend=chart.nextElementSibling;
  if(legend?.classList.contains('legend'))body.append(legend.cloneNode(true));
  const values=container?.querySelector('.v2-values .table-wrap,.v2-values table');
  if(values){const detail=values.cloneNode(true);body.append(detail)}
  else if(chart.matches('svg')){
   const tips=[...chart.querySelectorAll('circle > title,rect > title,path > title')].map(e=>e.textContent).filter(Boolean);
   if(tips.length){
    const details=document.createElement('details'),summary=document.createElement('summary'),list=document.createElement('ul');
    summary.textContent='수치 표';
    for(const tip of tips){const li=document.createElement('li');li.textContent=tip;list.append(li)}
    details.append(summary,list);body.append(details);
   }
  }
  if(!dialog.open)dialog.showModal();
  close.focus();
 }
 function bind(){
  for(const chart of document.querySelectorAll(selector)){
   if(dialog.contains(chart)||chart.hasAttribute('data-chart-zoom'))continue;
   chart.setAttribute('data-chart-zoom','true');
   chart.setAttribute('tabindex','0');
   chart.setAttribute('aria-description','클릭 또는 Enter 키로 확대');
   // A compact explicit affordance, in addition to clicking the plot itself.
   const button=document.createElement('button');
   button.type='button';button.className='chart-expand-button';button.textContent='확대 ↗';
   button.setAttribute('aria-label',(chart.getAttribute('aria-label')||'차트')+' 확대');
   button.addEventListener('click',()=>inspect(chart));
   chart.before(button);
  }
 }
 document.addEventListener('click',event=>{const chart=event.target.closest?.(selector);if(chart&&!dialog.contains(chart)&&!event.target.closest('button,a,input,select'))inspect(chart)});
 document.addEventListener('keydown',event=>{const chart=event.target.closest?.(selector);if(chart&&!dialog.contains(chart)&&event.target===chart&&['Enter',' '].includes(event.key)){event.preventDefault();inspect(chart)}});
 close.addEventListener('click',()=>dialog.close());
 dialog.addEventListener('click',event=>{if(event.target===dialog){const r=dialog.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)dialog.close()}});
 dialog.addEventListener('close',()=>{body.replaceChildren();if(origin?.isConnected)origin.focus({preventScroll:true});origin=null});
 const observer=new MutationObserver(bind);observer.observe(document.body,{childList:true,subtree:true});bind();
})();
