import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

class Element {
  constructor(){this.hidden=false;this.open=false;this.dataset={};this.attrs={};this.events={};this.children=[];this.scrollTop=0;this.textContent='';this.span={textContent:''}}
  setAttribute(k,v){this.attrs[k]=v}
  removeAttribute(k){delete this.attrs[k];if(k==='value')delete this.value}
  addEventListener(k,v){this.events[k]=v}
  querySelector(selector){return selector==='ul'?this.list:this.span}
  replaceChildren(...nodes){this.children=nodes;for(const n of nodes)n.parent=this}
  append(...nodes){this.children.push(...nodes)}
  showModal(){this.open=true}
  close(){this.open=false}
  click(){this.events.click?.({})}
}
function progressHarness(){
  const ids=new Map(['analysis-progress','progress-resume','progress-title','progress-detail','progress-state','progress-bar','progress-count','progress-results','progress-dismiss','progress-hint','progress-elapsed','progress-activity'].map(id=>[id,new Element()]));
  ids.get('progress-activity').list=new Element();
  const timeouts=new Map();let count=0;
  const context={window:{},document:{querySelector:q=>ids.get(q.slice(1)),getElementById:id=>ids.get(id),createElement:()=>new Element()},Date,Map,Number,
    setTimeout:fn=>{const id=++count;timeouts.set(id,fn);return id},clearTimeout:id=>timeouts.delete(id),setInterval:()=>1,clearInterval:()=>{}};
  vm.runInNewContext(readFileSync(new URL('../ci_studio/static/progress.js',import.meta.url),'utf8'),context);
  return {p:context.window.CIProgress,el:id=>ids.get(id),flush(){const callbacks=[...timeouts.values()];timeouts.clear();callbacks.forEach(fn=>fn())}};
}

test('job popup uses measured progress and can minimize, resume, and finish',()=>{
 const {p,el}=progressHarness();const id=p.begin('주석 수집',{kind:'job',total:5,completed:0});
 assert.equal(el('analysis-progress').open,true);assert.equal(p.hasJob(),true);
 p.update(id,{completed:2,rows:[{label:'2021년',value:'수집 완료'}]});assert.equal(el('progress-bar').value,2);assert.equal(el('progress-bar').max,5);
 el('progress-dismiss').click();assert.equal(el('analysis-progress').open,false);assert.equal(el('progress-resume').hidden,false);assert.equal(p.hasJob(),true);
 el('progress-resume').click();assert.equal(el('analysis-progress').open,true);
 p.complete(id,{title:'수집 완료'});assert.equal(el('analysis-progress').dataset.status,'complete');assert.equal(p.hasJob(),false);
 el('progress-dismiss').click();assert.equal(el('analysis-progress').open,false);assert.equal(el('progress-resume').hidden,true);
});

test('finishing one concurrent request leaves the other request visible',async()=>{
 const {p,el,flush}=progressHarness();let first,second;
 const a=p.run('비교 분석',()=>new Promise(resolve=>first=resolve));
 const b=p.run('위험 분석',()=>new Promise(resolve=>second=resolve));flush();assert.equal(el('progress-title').textContent,'위험 분석');
 first();await a;assert.equal(el('analysis-progress').open,true);assert.equal(el('progress-title').textContent,'위험 분석');
 second();await b;assert.equal(el('analysis-progress').open,false);
});

test('failure ends the spinner and expired-auth suspension prevents reopening',async()=>{
 const {p,el}=progressHarness();await assert.rejects(p.run('원문 분석',async()=>{throw Error('원문 미확보')}));
 assert.equal(el('analysis-progress').dataset.status,'error');assert.equal(el('progress-detail').textContent,'원문 미확보');assert.equal(el('progress-dismiss').textContent,'확인');
 p.suspend();assert.equal(el('analysis-progress').open,false);
 let reject;const late=p.run('분석',()=>new Promise((resolve,no)=>reject=no));p.suspend();reject(Error('로그인 필요'));await assert.rejects(late);assert.equal(el('analysis-progress').open,false);
});

function themeHarness(saved=new Map(),systemDark=false){
 const root=new Element(),button=new Element(),meta=new Element(),events={};let onChange;
 const media={matches:systemDark,addEventListener:(event,fn)=>onChange=fn};
 const context={window:{matchMedia:()=>media},localStorage:{getItem:key=>saved.get(key)||null,setItem:(key,value)=>saved.set(key,value)},document:{documentElement:root,querySelector:q=>q.startsWith('meta')?meta:button,addEventListener:(event,fn)=>events[event]=fn}};
 vm.runInNewContext(readFileSync(new URL('../ci_studio/static/theme.js',import.meta.url),'utf8'),context);events.DOMContentLoaded();
 return {theme:context.window.CITheme,root,button,changeSystem(value){media.matches=value;onChange()}};
}
test('theme preference survives reload and overrides later OS changes',()=>{
 const saved=new Map();const a=themeHarness(saved);assert.equal(a.root.dataset.theme,'light');a.theme.toggle();assert.equal(a.root.dataset.theme,'dark');
 const b=themeHarness(saved);assert.equal(b.root.dataset.theme,'dark');b.changeSystem(false);assert.equal(b.root.dataset.theme,'dark');assert.equal(b.button.attrs['aria-pressed'],'true');
});
test('theme follows OS preference until the user chooses a theme',()=>{
 const a=themeHarness(new Map(),true);assert.equal(a.root.dataset.theme,'dark');a.changeSystem(false);assert.equal(a.root.dataset.theme,'light');
});

test('logout stays hidden while auth is disabled or pending and returns with authenticated access',async()=>{
 const html=readFileSync(new URL('../ci_studio/static/index.html',import.meta.url),'utf8');
 assert.match(html,/<button id="logout-button" class="quiet hidden" data-action="logout"/);
 const script=readFileSync(new URL('../ci_studio/static/app.js',import.meta.url),'utf8');
 let hidden=true;
 const context=vm.createContext({state:{authRequired:false},$:selector=>{assert.equal(selector,'#logout-button');return {classList:{toggle:(cls,value)=>{assert.equal(cls,'hidden');hidden=value}}}}});
 vm.runInContext(script.slice(script.indexOf('function syncAuthControls('),script.indexOf('async function api(')),context);
 for(const [required,authenticated,expected] of [[false,true,true],[true,false,true],[true,true,false],[false,true,true],[undefined,undefined,true]]){
  vm.runInContext('syncAuthControls('+String(required)+','+String(authenticated)+')',context);
  assert.equal(hidden,expected);assert.equal(context.state.authRequired,required===true);
 }
 assert.match(script,/const auth=await api\('\/api\/auth\/status'\);syncAuthControls\(auth.required,auth.authenticated\)/);
 assert.match(script,/'logout':async\(\)=>\{if\(!state.authRequired\)return;/);
});

test('filing analysis and collection use the same selected year range',async()=>{
 const html=readFileSync(new URL('../ci_studio/static/index.html',import.meta.url),'utf8');
 const selector=html.match(/<select id="filing-years">([\s\S]*?)<\/select>/)[1];
 const options=[...selector.matchAll(/value="(\d+)"( selected)?/g)];
 const years=Object.assign(new Element(),{
  options:options.map(option=>({value:option[1]})),
  value:options.find(option=>option[2])[1],
 });
 assert.equal(years.value,'5');
 const fields={
  'filing-years':years, 'year':{min:'2015'}, 'asof':{}, 'period':{value:'annual',addEventListener(){}},
  'quarter':{value:'4'}, 'scope':{value:'CFS'}, 'news':{checked:false}, 'login-form':new Element(),
 };
 const saved=new Map([['ci-company','sample'],['ci-filing-years','3']]);
 const requests=[];
 const context=vm.createContext({
  document:{querySelector:q=>fields[q.slice(1)],addEventListener(){}},
  window:{addEventListener(){},CIProgress:{begin(){return 1}}},
  sessionStorage:{getItem:key=>saved.get(key),setItem:(key,value)=>saved.set(key,value)},
  URLSearchParams,
  fetch:async(path,options)=>{
   if(path==='/api/auth/status')return new Promise(()=>{});
   requests.push({path,body:options.body});
   const query=new URLSearchParams(path.split('?')[1]);
   return {ok:true,json:async()=>path.startsWith('/api/filing-analysis/')?{
    company:'Sample',period:'annual',year:Number(query.get('year')),start_year:Number(query.get('start_year')),
    scope:'CFS',as_of:'2026-12-21',
   }:{job_id:1}};
  },
 });
 for(const script of ['filing-ui.js','app.js']){
  vm.runInContext(readFileSync(new URL('../ci_studio/static/'+script,import.meta.url),'utf8'),context);
 }
 vm.runInContext("state.filingTab='notes'; filingNotes=()=>''; render=async()=>{}; pollCollection=()=>{}",context);
 fields.year.value='2025';
 assert.equal(years.value,'3');
 assert.match(await vm.runInContext('filingPage()',context),/2023~2025년 · 3개년/);
 await vm.runInContext('collectRange()',context);
 assert.deepEqual(JSON.parse(requests[1].body).start_year,2023);
 assert.deepEqual(JSON.parse(requests[1].body).end_year,2025);

 years.value='10';
 years.events.change();
 assert.equal(saved.get('ci-filing-years'),'10');
 assert.match(await vm.runInContext('filingPage()',context),/2016~2025년 · 10개년/);
 fields.year.value='2016';
 assert.match(await vm.runInContext('filingPage()',context),/2015~2016년 · 2개년/);
});

test('progress dialog withholds incomplete result rows and reveals them only on completion',()=>{
 const {p,el}=progressHarness();
 const id=p.begin('자료 수집',{kind:'job',total:5,completed:0});
 p.update(id,{completed:2,rows:[{label:'2021',value:'공시 미확인',error:true}]});
 assert.equal(el('progress-results').children.length,0);
 assert.equal(el('progress-bar').value,2);
 p.complete(id,{error:true});
 assert.equal(el('progress-results').children.length,1);
 assert.equal(el('progress-results').children[0].children[1].textContent,'공시 미확인');
});


test('a superseded loading dialog does not cover the newer completed results',()=>{
 const {p,el,flush}=progressHarness();
 const earlier=p.begin('이전 조사',{delay:120});
 const latest=p.begin('새 기업 조사',{delay:250});flush();
 assert.equal(el('progress-title').textContent,'새 기업 조사');
 p.end(latest);
 assert.equal(el('analysis-progress').open,false);
 assert.equal(el('progress-resume').hidden,false); // earlier job still accessible
 p.end(earlier);
 assert.equal(el('progress-resume').hidden,true);
});
test('successful manual collection keeps receipt accessible without a blocking popup',()=>{
 const {p,el}=progressHarness();
 const id=p.begin('공시 수집',{kind:'job'});
 p.complete(id,{title:'수집 완료',minimized:true,rows:[{label:'2025년',value:'완료'}]});
 assert.equal(el('analysis-progress').open,false);assert.equal(p.hasJob(),false);
 assert.equal(el('progress-resume').span.textContent,'처리 결과 확인');
 // A stale poll must not revive the completed spinner.
 p.update(id,{status:'running'});assert.equal(p.hasJob(),false);
 el('progress-resume').click();assert.equal(el('analysis-progress').dataset.status,'complete');
 assert.equal(el('progress-results').children.length,1);
 el('progress-dismiss').click();assert.equal(el('progress-resume').hidden,true);
});
test('minimizing current operation also hides delayed older modal',()=>{
 const {p,el,flush}=progressHarness();
 const a=p.begin('이전 조사',{delay:250});const b=p.begin('최신 조사');
 el('progress-dismiss').click();flush();assert.equal(el('analysis-progress').open,false);
 p.end(b);assert.equal(el('analysis-progress').open,false);p.end(a);
 assert.equal(el('progress-resume').hidden,true);
});

test('an older delayed failure does not reopen the modal after newer results',()=>{
 const {p,el,flush}=progressHarness();
 const old=p.begin('이전 요청',{delay:250});
 const newer=p.begin('현재 화면');
 p.end(newer);
 p.complete(old,{error:true,title:'이전 요청 오류'});
 flush();
 assert.equal(el('analysis-progress').open,false);
 assert.equal(el('progress-resume').hidden,false);
 el('progress-resume').click();
 assert.equal(el('analysis-progress').dataset.status,'error');
});

test('company search keeps every previous, delayed and newly started request in the background',()=>{
 const {p,el,flush}=progressHarness();
 const overdue=p.begin('이전 기업 수집',{kind:'job'});
 const delayed=p.begin('이전 분석',{delay:250});
 p.setForegroundBlocked(true);
 assert.equal(el('analysis-progress').open,false);
 const next=p.begin('검색 중 후속 분석',{delay:120});
 flush();assert.equal(el('analysis-progress').open,false);
 assert.equal(el('progress-resume').hidden,true);
 // Even a late error or job completion must not reclaim focus.
 p.complete(overdue,{title:'이전 수집 완료',minimized:false});
 p.update(next,{minimized:false,detail:'후속 요청'});
 assert.equal(el('analysis-progress').open,false);
 p.setForegroundBlocked(false);
 assert.equal(el('analysis-progress').open,false);
 assert.equal(el('progress-resume').hidden,false);
 p.end(delayed);p.end(next);
 assert.equal(el('analysis-progress').open,false);
 el('progress-resume').click();
 assert.equal(el('analysis-progress').dataset.status,'complete');
 p.end(overdue);
 assert.equal(el('analysis-progress').open,false);
});
test('automatic page progress is non-blocking without losing the resume control',()=>{
 const {p,el,flush}=progressHarness();
 const id=p.begin('기업 요약 자료 확인 중',{delay:250,minimized:true});
 flush();assert.equal(el('analysis-progress').open,false);
 assert.equal(el('progress-resume').hidden,false);
 p.end(id);assert.equal(el('analysis-progress').open,false);
 assert.equal(el('progress-resume').hidden,true);
});

test('live activity synchronizes inline and popup, stays minimized, and clears on completion',()=>{
 const {p,el,flush}=progressHarness(),inline=new Element();inline.list=new Element();
 const id=p.begin('기업 요약',{minimized:true,delay:250,activity:[{label:'사업정보',text:'공시 확인 중',state:'running'}]});
 p.attachInline(id,inline);flush();
 assert.equal(el('analysis-progress').open,false);
 assert.equal(inline.list.children[0].children[1].children[1].textContent,'공시 확인 중');
 const updated=[{label:'사업정보',text:'2025년 · 원문 수집 중',state:'running'}];
 p.update(id,{activity:updated});
 el('progress-resume').click();
 assert.equal(el('analysis-progress').open,true);
 assert.equal(el('progress-activity').list.children[0].children[1].children[1].textContent,updated[0].text);
 p.end(id);
 assert.equal(inline.hidden,true);assert.equal(el('analysis-progress').open,false);assert.equal(el('progress-resume').hidden,true);
 p.update(id,{activity:[{label:'old',text:'late'}]});
 assert.equal(el('analysis-progress').open,false);assert.equal(inline.hidden,true);
});

test('activity follows changed offscreen rows both down and up, never on identical polls',()=>{
 const {p}=progressHarness(),container=new Element(),list=new Element();container.list=list;
 const scrolls=[];
 list.getBoundingClientRect=()=>({top:100,bottom:220,height:120});
 list.scrollTo=opts=>{scrolls.push(opts);list.scrollTop=opts.top};
 const replace=list.replaceChildren.bind(list);
 list.replaceChildren=(...nodes)=>{
  replace(...nodes);
  for(const [i,n] of nodes.entries())n.getBoundingClientRect=()=>({top:100+i*64-list.scrollTop,bottom:164+i*64-list.scrollTop,height:64});
 };
 const rows=Array.from({length:6},(_,i)=>({key:'task'+i,label:'자료 '+i,text:'저장 확인',state:'waiting'}));
 p.paintActivity(container,rows);list.scrollTop=0;scrolls.length=0;
 const first=list.children[0],last=list.children[5];
 const lower=rows.map((r,i)=>i===5?{...r,text:'원문 파싱',state:'running',updated:5}:r);
 p.paintActivity(container,lower);
 assert.equal(scrolls.length,1);assert.ok(scrolls[0].top>200);assert.equal(list.children[0],first);assert.notEqual(list.children[5],last);
 assert.equal(list.children[5].dataset.activityChanged,'true');
 p.paintActivity(container,lower);
 assert.equal(scrolls.length,1);
 const upper=lower.map((r,i)=>i===0?{...r,text:'공시 검증',state:'running',updated:6}:r);
 p.paintActivity(container,upper);
 assert.equal(scrolls.length,2);assert.equal(scrolls[1].top,0);
 assert.equal(list.children[5].dataset.activityChanged,'false');
 p.paintActivity(container,[]);assert.equal(container.hidden,true);
 assert.equal(list.children.length,0);assert.equal(scrolls.length,2);
});
