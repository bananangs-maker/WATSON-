'use strict';
// Read the running checkpoint service's status, without changing data or
// participating in analysis rendering, loading dialogs or session recovery.
(()=>{
 const POLL_MS=10000, TIMEOUT_MS=6000;
 const el=document.getElementById('storage-live');
 if(!el)return;
 const label=el.querySelector('.storage-live-label');
 let running=false, timer=null, request=null, generation=0;

 function paint(payload){
  let mode='unknown', text='확인 중', detail='Turso 저장 상태를 확인하고 있습니다.';
  if(payload){
   if(payload.mode==='active'){
    if(payload.error){mode='warning';text='저장 지연';detail='자동 저장에 문제가 발생했습니다.'}
    else if(payload.syncing){mode='saving';text='저장 중';detail='변경 자료를 Turso에 저장하고 있습니다.'}
    else if(payload.last_saved){mode='live';text='LIVE';detail='Turso 자동 저장 사용 중입니다.'}
    else{mode='saving';text='첫 저장 대기';detail='첫 번째 저장본을 확인하고 있습니다.'}
   }else if(payload.mode==='local'){mode='local';text='임시 저장';detail='현재 자료는 서버에 임시 저장되고 있습니다.'}
   else if(payload.mode==='paused'){mode='warning';text='저장 중단';detail='Turso 자동 저장이 중단되었습니다.'}
   else{mode='unknown';text='확인 불가';detail='Turso 저장 상태를 확인하지 못했습니다.'}
   if(payload.last_saved){
    const date=new Date(payload.last_saved);
    if(Number.isFinite(date.getTime()))detail+=' 마지막 저장 '+date.toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})+' (한국 시간).';
   }
  }
  if(el.dataset.status!==mode)el.dataset.status=mode;
  if(label.textContent!==text)label.textContent=text;
  if(el.title!==detail){el.title=detail;el.setAttribute('aria-label',detail)}
 }

 function clearTimer(){if(timer!==null){clearTimeout(timer);timer=null}}
 function schedule(){
  clearTimer();
  if(running&&!document.hidden)timer=setTimeout(()=>{timer=null;void refresh()},POLL_MS);
 }
 async function refresh(){
  if(!running||document.hidden||request)return;
  clearTimer();
  const version=generation, controller=new AbortController();
  request=controller;
  let timeout;
  try{
   const read=async()=>{
    const res=await fetch('/api/workspace/storage',{method:'GET',cache:'no-store',credentials:'same-origin',signal:controller.signal});
    if(res.status===401)return {unauthorized:true};
    if(!res.ok)throw Error('storage status');
    return await res.json();
   };
   // Bound both the response and its body, even if abort is ignored.
   const status=await Promise.race([read(),new Promise((_,reject)=>{
    timeout=setTimeout(()=>{controller.abort();reject(Error('storage timeout'))},TIMEOUT_MS);
   })]);
   if(!running||version!==generation)return;
   if(status?.unauthorized){stop();return}
   paint(status||{mode:'unknown'});
  }catch{
   if(running&&version===generation)paint({mode:'unknown'});
  }finally{
   clearTimeout(timeout);
   if(request===controller){request=null;schedule()}
  }
 }
 function start(){
  if(running){void refresh();return}
  running=true;generation++;
  el.hidden=false;paint(null);
  void refresh();
 }
 function stop(){
  running=false;generation++;clearTimer();
  request?.abort();request=null;
  el.hidden=true;paint(null);
 }
 document.addEventListener('visibilitychange',()=>{
  if(!running)return;
  if(document.hidden){
   generation++;clearTimer();request?.abort();request=null;
  }else void refresh();
 });
 window.CIStorageLive={start,stop,refresh};
})();
