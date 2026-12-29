import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code=fs.readFileSync(new URL('../ci_studio/static/app.js',import.meta.url),'utf8');
const apiCode=code.slice(code.indexOf('async function api('),code.indexOf('function toast('));
const searchCode=code.slice(code.indexOf('let catalogSearchSequence='),code.indexOf('async function finishReport'));
function context(fetch){
 const c=vm.createContext({state:{},fetch,AbortController,TypeError,Error,setTimeout:(fn,ms)=>setTimeout(fn,1),clearTimeout});
 vm.runInContext(apiCode,c);return c;
}
test('safe requests retry one transient 503, unsafe report mutations do not',async()=>{
 let n=0;const c=context(async()=>{n++;return n===1?{ok:false,status:503,json:async()=>({code:'database_busy',detail:'busy'})}:{ok:true,json:async()=>({ok:true})}});
 assert.equal((await vm.runInContext("api('/api/companies/dongjin/restore',{})",c)).ok,true);assert.equal(n,2);
 n=0;await assert.rejects(vm.runInContext("api('/api/reports',{})",c));assert.equal(n,1);
});
test('hung job HTTP call is aborted and retried only once',async()=>{
 let n=0;const c=context((_path,opt)=>new Promise((resolve,reject)=>{n++;opt.signal.addEventListener('abort',()=>{const e=Error('Abort');e.name='AbortError';reject(e)})}));
 await assert.rejects(vm.runInContext("api('/api/jobs/1')",c),/대기 시간이 초과/);assert.equal(n,2);
});
test('out of order company search response never overwrites latest result',async()=>{
 const input={value:'A'},box={innerHTML:''},requests=[];
 const c=vm.createContext({state:{},window:{CIProgress:{end(){}}},$:s=>s==='#company-search'?input:box,api:()=>new Promise(r=>requests.push(r)),esc:String,table:(_h,r)=>JSON.stringify(r),empty:(a,b)=>a+b});
 vm.runInContext(searchCode,c);
 const first=vm.runInContext('searchCompany()',c);input.value='B';const second=vm.runInContext('searchCompany()',c);
 const result=name=>({source:'DART',results:[{id:name,name}]});
 requests[1](result('B'));await second;requests[0](result('A'));await first;
 assert.match(box.innerHTML,/"B"/);assert.doesNotMatch(box.innerHTML,/"A"/);
});


test('a fetch or response body that ignores abort still settles at its deadline',async()=>{
 let calls=0;
 const first=context(()=>{calls++;return new Promise(()=>{})});
 await assert.rejects(vm.runInContext("api('/api/jobs/4')",first),/대기 시간이 초과/);
 assert.equal(calls,2);
 calls=0;
 const second=context(async()=>{calls++;return {ok:true,json:()=>new Promise(()=>{})}});
 await assert.rejects(vm.runInContext("api('/api/reports',{})",second),/대기 시간이 초과/);
 assert.equal(calls,1);
});
test('catalog completion followed by repeated indexing stops instead of restarting forever',async()=>{
 const input={value:'삼성'},box={innerHTML:''},active=new Set(),calls=[];
 let seq=0;
 const c=vm.createContext({state:{},window:{CIProgress:{begin(){active.add(++seq);return seq},end(id){active.delete(id)}}},
   $:s=>s==='#company-search'?input:box,api:async path=>{calls.push(path);return path.startsWith('/api/jobs/')?{status:'completed',operation:'catalog'}:{status:'indexing',job_id:1,operation:'catalog'}},
   esc:String,table:(_h,r)=>JSON.stringify(r),empty:(a,b)=>a+' '+b,setTimeout,clearTimeout});
 vm.runInContext(searchCode,c);
 await vm.runInContext('searchCompany()',c);await new Promise(r=>setImmediate(r));
 assert.equal(calls.length,3);
 assert.match(box.innerHTML,/갱신 후에도 조회 결과를 확인하지 못했습니다/);
 assert.equal(active.size,0);
});

function collectionHarness(job,selected='A'){
 const events=[],current={id:1,status:'running',company_id:'A',name:'A',detail:{results:[]},progressId:'p',total:1};
 const c=vm.createContext({state:{collection:current,company:selected},api:async()=>job,clearTimeout,setTimeout,
  $:()=>null,window:{CIProgress:{update:(id,v)=>events.push(['update',v]),complete:(id,v)=>events.push(['complete',v])}},
  render:async()=>events.push(['render']),toast:msg=>events.push(['toast',msg])});
 vm.runInContext(code.slice(code.indexOf('async function pollCollection('),code.indexOf('const actions={')),c);
 return {current,events,run:()=>vm.runInContext('pollCollection()',c)};
}
test('manual collection releases the foreground popup before rendering the completed page',async()=>{
 const h=collectionHarness({status:'completed',detail:{results:[{year:2025,status:'collected',facts:4}]}});
 await h.run();
 assert.equal(h.current.status,'completed');
 assert.equal(h.events[0][1].minimized,true);
 assert.equal(h.events[1][0],'complete');
 assert.equal(h.events[1][1].minimized,true);
 assert.equal(h.events[1][1].error,false);
 assert.equal(h.events[2][0],'render');
});
test('manual collection completion cannot force a refresh on a different company',async()=>{
 const h=collectionHarness({status:'completed',detail:{results:[]}},'B');
 await h.run();
 assert.equal(h.events.some(e=>e[0]==='render'),false);
 assert.equal(h.events.find(e=>e[0]==='complete')[1].minimized,true);
});
test('unrecognized manual job state is not treated as success',async()=>{
 const h=collectionHarness({status:'unknown'});
 await h.run();
 assert.equal(h.current.status,'unverified');
 assert.equal(h.events.find(e=>e[0]==='complete')[1].error,true);
 assert.match(h.current.detail.reason,/상태를 확인하지 못했습니다/);
});
test('benchmark status waiting has a deadline and retains an unverified result',async()=>{
 const benchmark=fs.readFileSync(new URL('../ci_studio/static/benchmark-ui.js',import.meta.url),'utf8');
 const events=[],calls=[];let clock=0;
 const c=vm.createContext({
  state:{companies:[{id:'A',name:'A'}]},Date:{now:()=>clock},
  benchmarkRequest:()=>({demo:false,company_ids:['A'],start_year:2025,end_year:2025,scope:'CFS'}),
  api:async path=>{calls.push(path);return {job_id:9,operation:'col',started_at:'now'}},
  setTimeout:fn=>{clock+=300001;fn()},
  runBenchmark:async()=>events.push(['benchmark']),toast:()=>{},
  window:{CIProgress:{begin:()=>1,update:()=>{},complete:(_id,v)=>events.push(['complete',v])}}
 });
 vm.runInContext(benchmark.slice(benchmark.indexOf('async function fillBenchmark('),benchmark.indexOf("document.addEventListener('change'")),c);
 await vm.runInContext('fillBenchmark()',c);
 assert.deepEqual(calls,['/api/dart/collect/start']);
 const done=events.find(e=>e[0]==='complete')[1];
 assert.equal(done.minimized,true);assert.equal(done.rows[0].error,true);
 assert.match(done.rows[0].value,/서버에서 계속 진행될 수/);
});

test('manual start retries only an explicit idempotency key',async()=>{
 let calls=[];
 const c=context(async(path,opt)=>{calls.push([path,opt.body]);return calls.length===1?{ok:false,status:503,json:async()=>({code:'database_busy',detail:'busy'})}:{ok:true,json:async()=>({job_id:1})}});
 const result=await vm.runInContext("api('/api/dart/collect/start',{request_id:'retry-token'})",c);
 assert.equal(result.job_id,1);assert.equal(calls.length,2);assert.equal(calls[0][1],calls[1][1]);
 calls=[];await assert.rejects(vm.runInContext("api('/api/dart/collect/start',{})",c));assert.equal(calls.length,1);
});

test('a lost or replaced manual job reconnects using the exact original request',async()=>{
 const payload={company_id:'A',start_year:2023,end_year:2025,scope:'OFS',as_of:'2026-12-28',request_id:'original-request'};
 const current={id:7,operation:'original',startedAt:'first',payload,status:'running',company_id:'A',name:'A',detail:{results:[]},progressId:'p',total:3};
 const calls=[],events=[];
 const c=vm.createContext({state:{collection:current,company:'A'},api:async(path,body)=>{
  calls.push([path,body]);
  if(path==='/api/jobs/7')return {status:'completed',operation:'other',started_at:'new',detail:{request_id:'unrelated'}};
  if(path==='/api/dart/collect/start')return {job_id:8,operation:'original',started_at:'second'};
  return {status:'completed',operation:'original',started_at:'second',detail:{request_id:payload.request_id,results:[]}};
 },ensureCompanyReady:async id=>({id}),clearTimeout,setTimeout,$:()=>null,window:{CIProgress:{end(){},begin(){return 'next'},update(){},complete(_id,v){events.push(v)}}},render:async()=>{},toast(){}});
 vm.runInContext(code.slice(code.indexOf('async function pollCollection('),code.indexOf('const actions={')),c);
 await vm.runInContext('pollCollection()',c);
 assert.equal(current.status,'unverified');assert.equal(current.reconnect,true);
 await vm.runInContext('resumeCollection()',c);
 assert.equal(current.status,'completed');
 assert.deepEqual(calls.map(x=>x[0]),['/api/jobs/7','/api/dart/collect/start','/api/jobs/8']);
 assert.deepEqual(calls[1][1],payload);assert.equal(events.at(-1).error,false);
});

test('concurrent manual polling does not branch into duplicate status requests',async()=>{
 const current={id:1,status:'running',company_id:'A',name:'A',detail:{},progressId:'p',total:1};
 let resolve,calls=0;
 const c=vm.createContext({state:{collection:current,company:'A'},api:()=>{calls++;return new Promise(r=>resolve=r)},clearTimeout,setTimeout,$:()=>null,window:{CIProgress:{update(){},complete(){}}},render:async()=>{},toast(){}});
 vm.runInContext(code.slice(code.indexOf('async function pollCollection('),code.indexOf('const actions={')),c);
 const a=vm.runInContext('pollCollection()',c);await vm.runInContext('pollCollection()',c);
 assert.equal(calls,1);resolve({status:'completed',detail:{results:[]}});await a;
 assert.equal(current.status,'completed');assert.equal(current.polling,false);
});

test('company catalog indexing is inline only and terminal search results are selectable',async()=>{
 const input={value:'삼성'},box={innerHTML:''},calls=[];
 let beginCount=0;
 const c=vm.createContext({state:{route:'v2-summary'},window:{CIProgress:{begin(){beginCount++;return 'unexpected'},end(){}}},
   $:s=>s==='#company-search'?input:box,api:async path=>{
    calls.push(path);
    if(calls.length===1)return {status:'indexing',job_id:1};
    if(path.startsWith('/api/jobs/'))return {status:'completed'};
    return {source:'DART',results:[{id:'samsung',name:'삼성전자',stock_code:'005930',corp_code:'00126380'}]};
   },esc:String,table:(_h,r)=>JSON.stringify(r),empty:(a,b)=>a+' '+b,setTimeout,clearTimeout});
 vm.runInContext(searchCode,c);
 await vm.runInContext('searchCompany()',c);await new Promise(r=>setImmediate(r));
 assert.equal(calls.length,3);
 assert.equal(beginCount,0);
 assert.match(box.innerHTML,/삼성전자/);
 assert.match(box.innerHTML,/data-watch/);
 assert.doesNotMatch(box.innerHTML,/class="loading"/);
});

test('a late company watch reply cannot replace a newer search selection',async()=>{
 const input={value:'A'},box={innerHTML:''};let resolve;
 const c=vm.createContext({state:{companySearchOpen:true,company:'original'},window:{CIProgress:{end(){}}},
  $:s=>s==='#company-search'?input:box,api:()=>new Promise(r=>resolve=r),clearTimeout,setTimeout});
 vm.runInContext(searchCode,c);
 const selecting=vm.runInContext("selectSearchCompany('A')",c);
 // The user changed the query before the watch request returned.
 vm.runInContext('cancelCatalogSearch()',c);input.value='B';resolve({status:'updated'});await selecting;
 assert.equal(c.state.company,'original');
});
