/* Progress is driven by requests and job results, never an estimated percentage. */
(()=>{
  const tasks=new Map();let sequence=0,ticker;
  const dialog=document.querySelector('#analysis-progress');
  const floating=document.querySelector('#progress-resume');
  const el=id=>document.getElementById(id);
  const newest=list=>list.at(-1);
  function current(){return newest([...tasks.values()].filter(t=>t.shown&&!t.minimized))}
  function render(){
    const t=current();
    floating.hidden=!tasks.size||!!t;
    if(!t){if(dialog.open)dialog.close();const other=newest([...tasks.values()]);if(other)floating.querySelector('span').textContent=other.status==='running'?other.title:'처리 결과 확인';if(!tasks.size){clearInterval(ticker);ticker=null}return}
    el('progress-title').textContent=t.title;
    el('progress-detail').textContent=t.detail||'공식 자료를 확인하고 있습니다.';
    dialog.dataset.status=t.status;
    el('progress-state').textContent=t.status==='running'?'PROCESSING':t.status==='complete'?'COMPLETED':'REVIEW REQUIRED';
    const measured=Number.isFinite(t.completed)&&Number.isFinite(t.total)&&t.total>0;
    const bar=el('progress-bar');
    if(measured){bar.max=t.total;bar.value=Math.min(t.completed,t.total);el('progress-count').textContent=`처리한 기간 ${t.completed} / ${t.total}`}
    else{bar.max=1;bar.removeAttribute('value');el('progress-count').textContent=t.status==='running'?'실제 응답을 기다리고 있습니다.':''}
    bar.hidden=t.status!=='running'&&!measured;
    const list=el('progress-results');list.replaceChildren();
    for(const row of t.rows||[]){const li=document.createElement('li');const label=document.createElement('b');label.textContent=row.label;const value=document.createElement('span');value.textContent=row.value;li.append(label,value);if(row.error)li.className='progress-row-error';list.append(li)}
    el('progress-dismiss').textContent=t.status==='running'?'백그라운드에서 계속':t.status==='error'?'확인':'결과 보기';
    el('progress-hint').textContent=t.status==='running'?'창을 내려도 처리는 계속됩니다. 브라우저를 닫으면 진행 알림은 종료됩니다.':'완료된 자료와 검토가 필요한 항목을 확인하십시오.';
    if(!dialog.open)dialog.showModal();
    if(!ticker)ticker=setInterval(()=>{const active=current();if(active)el('progress-elapsed').textContent=`경과 ${Math.floor((Date.now()-active.started)/1000)}초`},1000);
    el('progress-elapsed').textContent=`경과 ${Math.floor((Date.now()-t.started)/1000)}초`;
  }
  function begin(title,options={}){
    const id='operation-'+(++sequence);
    const t={id,title,detail:'',status:'running',started:Date.now(),kind:'request',shown:false,minimized:false,...options};tasks.set(id,t);
    const show=()=>{if(tasks.has(id)){t.shown=true;render()}};
    if(t.delay)t.timer=setTimeout(show,t.delay);else show();
    return id;
  }
  function update(id,values){const t=tasks.get(id);if(t){Object.assign(t,values);render()}}
  function end(id){const t=tasks.get(id);if(t){clearTimeout(t.timer);tasks.delete(id);render()}}
  function complete(id,values={}){const t=tasks.get(id);if(!t)return;clearTimeout(t.timer);Object.assign(t,{status:values.error?'error':'complete',shown:true},values);render()}
  function dismiss(){const t=current();if(!t)return;if(t.status==='running'){t.minimized=true;render()}else end(t.id)}
  async function run(title,work,detail=''){
    const id=begin(title,{detail,delay:120});
    try{const result=await work();end(id);return result}
    catch(e){complete(id,{title:'분석을 완료하지 못했습니다.',detail:e.message,error:true});throw e}
  }
  el('progress-dismiss').addEventListener('click',dismiss);
  dialog.addEventListener('cancel',event=>{event.preventDefault();dismiss()});
  floating.addEventListener('click',()=>{const t=newest([...tasks.values()]);if(t){t.minimized=false;t.shown=true;render()}});
  window.CIProgress={begin,update,end,complete,run,hasJob:()=>[...tasks.values()].some(t=>t.kind==='job'&&t.status==='running'),suspend(){for(const t of tasks.values())clearTimeout(t.timer);tasks.clear();render()}};
})();
