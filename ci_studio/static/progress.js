/* Progress is driven by requests and job results, never an estimated percentage. */
(()=>{
  const tasks=new Map();let sequence=0,ticker,foregroundBlocked=false;
  const dialog=document.querySelector('#analysis-progress');
  const floating=document.querySelector('#progress-resume');
  const el=id=>document.getElementById(id);
  const newest=list=>list.at(-1);
  function current(){if(foregroundBlocked)return;return newest([...tasks.values()].filter(t=>t.shown&&!t.minimized))}
  function render(){
    const t=current();
    floating.hidden=foregroundBlocked||!!t||![...tasks.values()].some(task=>task.shown);
    if(!t){if(dialog.open)dialog.close();const shown=[...tasks.values()].filter(task=>task.shown);const other=newest(shown.filter(task=>task.status==='running'))||newest(shown);if(other)floating.querySelector('span').textContent=other.status==='running'?other.title:'처리 결과 확인';if(ticker){clearInterval(ticker);ticker=null}return}
    el('progress-title').textContent=t.title;
    el('progress-detail').textContent=t.detail||'';
    dialog.dataset.status=t.status;
    el('progress-state').textContent=t.status==='running'?'처리 중':t.status==='complete'?'완료':'확인 필요';
    const measured=Number.isFinite(t.completed)&&Number.isFinite(t.total)&&t.total>0;
    const bar=el('progress-bar');
    if(measured){bar.max=t.total;bar.value=Math.min(t.completed,t.total);el('progress-count').textContent=`처리한 기간 ${t.completed} / ${t.total}`}
    else{bar.max=1;bar.removeAttribute('value');el('progress-count').textContent=''}
    bar.hidden=t.status!=='running'&&!measured;
    const list=el('progress-results');list.replaceChildren();
    for(const row of t.status==='running'?[]:(t.rows||[])){const li=document.createElement('li');const label=document.createElement('b');label.textContent=row.label;const value=document.createElement('span');value.textContent=row.value;li.append(label,value);if(row.error)li.className='progress-row-error';list.append(li)}
    el('progress-dismiss').textContent=t.status==='running'?'백그라운드에서 계속':t.status==='error'?'확인':'결과 보기';
    el('progress-hint').textContent='';
    if(!dialog.open)dialog.showModal();
    if(!ticker)ticker=setInterval(()=>{const active=current();if(active)el('progress-elapsed').textContent=`경과 ${Math.floor((Date.now()-active.started)/1000)}초`},1000);
    el('progress-elapsed').textContent=`경과 ${Math.floor((Date.now()-t.started)/1000)}초`;
  }
  function begin(title,options={}){
    const id='operation-'+(++sequence);
    const t={id,order:sequence,title,detail:'',status:'running',started:Date.now(),kind:'request',shown:false,minimized:false,...options};if(foregroundBlocked)t.minimized=true;tasks.set(id,t);
    const show=()=>{
      if(!tasks.has(id)||t.status!=='running')return;
      // A new foreground operation supersedes earlier dialogs, but earlier
      // jobs remain available in the resume control instead of being cancelled.
      const previous=[...tasks.values()].filter(other=>other!==t);
      if(foregroundBlocked||t.order<sequence||previous.some(other=>other.order>t.order&&other.shown&&!other.minimized))t.minimized=true;
      else if(!t.minimized)for(const other of previous)if(other.order<t.order)other.minimized=true;
      t.shown=true;render();
    };
    if(t.delay)t.timer=setTimeout(show,t.delay);else show();
    return id;
  }
  function update(id,values){const t=tasks.get(id);if(t&&t.status==='running'){const minimized=t.minimized;Object.assign(t,values);if(minimized||foregroundBlocked)t.minimized=true;render()}}
  function end(id){const t=tasks.get(id);if(t){clearTimeout(t.timer);tasks.delete(id);render()}}
  function complete(id,values={}){const t=tasks.get(id);if(!t||t.status!=='running')return;clearTimeout(t.timer);const minimized=t.minimized;Object.assign(t,{status:values.error?'error':'complete',shown:true,...(!t.shown&&t.order<sequence?{minimized:true}:{})},values);if(minimized||foregroundBlocked)t.minimized=true;render()}
  function setForegroundBlocked(blocked){
    foregroundBlocked=Boolean(blocked);
    if(foregroundBlocked)for(const task of tasks.values())task.minimized=true;
    render();
  }
  function dismiss(){const t=current();if(!t)return;if(t.status==='running'){for(const task of tasks.values())task.minimized=true;render()}else end(t.id)}
  async function run(title,work,detail=''){
    const id=begin(title,{detail,delay:120});
    try{const result=await work();end(id);return result}
    catch(e){complete(id,{title:'분석을 완료하지 못했습니다.',detail:e.message,error:true});throw e}
  }
  el('progress-dismiss').addEventListener('click',dismiss);
  dialog.addEventListener('cancel',event=>{event.preventDefault();dismiss()});
  floating.addEventListener('click',()=>{if(foregroundBlocked)return;const shown=[...tasks.values()].filter(task=>task.shown);const t=newest(shown.filter(task=>task.status==='running'))||newest(shown);if(t){t.minimized=false;t.shown=true;render()}});
  window.CIProgress={begin,update,end,complete,run,setForegroundBlocked,hasJob:()=>[...tasks.values()].some(t=>t.kind==='job'&&t.status==='running'),suspend(){for(const t of tasks.values())clearTimeout(t.timer);tasks.clear();render()}};
})();
