import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code=fs.readFileSync(new URL('../ci_studio/static/v2.js',import.meta.url),'utf8');
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ctx=vm.createContext({colors:['#1557e8','#222'],esc,num:(x)=>String(x),empty:(a,b)=>a+' '+b,table:(h,r)=>JSON.stringify([h,r]),chart:()=>'<svg></svg>',sourceBtn:id=>'source'+id, panel:(t,b)=>t+b,state:{route:'v2-summary'}});
vm.runInContext(code,ctx);
const js=src=>vm.runInContext(src,ctx);
test('null is not drawn as zero; explicit axis and true zero retained',()=>{
 const markup=js("v2Chart(['2024','2025','2026'],[{name:'매출',unit:'억원',values:[null,0,2]},{name:'부채비율',unit:'%',values:[100,120,null]}],'실적','bar')");
 assert.match(markup,/억원/);assert.match(markup,/%/);assert.doesNotMatch(markup,/NaN|Infinity/);
 assert.doesNotMatch(markup,/매출 2024:/);assert.match(markup,/매출 2025: 0/);
});
test('division changes break line; labels escape markup',()=>{
 const markup=js("v2Chart(['2024','2025'],[{name:'<script>',unit:'%',values:[4,5],breaks:[false,true]}],'test')");
 assert.match(markup,/&lt;script&gt;/);assert.doesNotMatch(markup,/<script>/);assert.match(markup,/d="M[^"]+ M/);
});
test('missing or ambiguous official values remain unavailable',()=>{
 assert.equal(js("v2UniqueNum([{x:'-'},{x:'2'},{x:'3'}],'x')"),null);
 assert.equal(js("v2RawNumber('-')"),null);
 assert.equal(js("v2UniqueNum([{x:'0'}],'x')"),0);
});
test('empty employee and dividend results render honest empty state',()=>{
 assert.match(js("v2Staff({},null)"),/수치 미확인/);
 assert.match(js("v2Shareholder({})"),/수치 미확인/);
});
test('dashboard navigation excludes retired pages but preserves analysis tabs',()=>{
 assert.deepEqual(Array.from(js('V2_ROUTES')),['v2-summary','v2-business','v2-people','v2-patents','v2-disclosures','v2-finance','v2-fundamental','v2-valuation','v2-debt']);
 assert.deepEqual(Array.from(js('V2_TABS["v2-business"]')),['사업부문','사업지역','업황','가동률','연구개발비','자회사·출자','지분구조','생산시설']);
 assert.deepEqual(Array.from(js('V2_TABS["v2-people"]')),['인력 구성','급여·생산성','경영진 구성','학력·경력','임원 보수','임원 명단']);
 assert.equal(js('V2_TABS["v2-disclosures"].length'),6);
 const app=fs.readFileSync(new URL('../ci_studio/static/app.js',import.meta.url),'utf8');
 const html=fs.readFileSync(new URL('../ci_studio/static/index.html',import.meta.url),'utf8');
 assert.doesNotMatch(app.match(/const menus=.*?;/s)[0],/v2-shareholder|v2-stock|v2-integrations/);
 assert.doesNotMatch(app,/dataStatusCard\(\)|OpenDART 키 적용/);
 assert.doesNotMatch(html,/공시 원문과 수치를 확인하는|모든 판단에는 출처와 기준일/);
});
test('retired maturity and liquidation tab falls back to income statement while debt analysis remains',()=>{
 assert.deepEqual(Array.from(js('V2_TABS["v2-finance"]')),['손익계산서','재무상태표','현금흐름표','공시 원문']);
 js("state.route='v2-finance';v2State.tabs['v2-finance']='만기·현금화'");
 const markup=js('v2Subtabs("v2-finance")');
 assert.doesNotMatch(markup,/만기·현금화/);
 assert.match(markup,/data-value="손익계산서" aria-pressed="true"/);
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['market']);
 js("state.route='v2-debt'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['debt']);
 assert.ok(js('V2_TABS["v2-debt"].includes("만기 일정")'));
 js("state.route='v2-fundamental';v2State.tabs['v2-fundamental']='유동성 갭'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['debt']);
 js("state.route='v2-summary';delete v2State.tabs['v2-finance'];delete v2State.tabs['v2-fundamental']");
});
test('prepare target follows menu, not provider configuration',()=>{
 js("state.route='v2-business';v2State.tabs['v2-business']='사업부문'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['business']);
 js("v2State.tabs['v2-business']='업황'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['industry']);
 js("state.route='v2-valuation'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['market']);
 js("state.route='v2-debt'");assert.deepEqual(Array.from(js('v2PrepareKind()')),['debt']);
});

test('only production facilities remain; retired tabs fall back to normal collectors',()=>{
 for(const [route,tab,expected] of [['v2-business','기업집단',['business']],['v2-business','생산시설',['public-factories']],['v2-business','기업개요',['business']],['v2-people','고용정보',['staff-employees']],['v2-finance','기관 재무정보',['market']]]){
  js('state.route='+JSON.stringify(route)+';v2State.tabs[state.route]='+JSON.stringify(tab));
  assert.deepEqual(Array.from(js('v2PrepareKind()')),expected);
 }
});
test('report preserves spans, tables, and escapes external content',()=>{
 const markup=js("v2ReportBlocks([{type:'paragraph',text:'<script>'},{type:'table',rows:[[{text:'품목',header:true,rowSpan:2,colSpan:1}],[{text:'전해액'}]]}])");
 assert.match(markup,/&lt;script&gt;/);assert.match(markup,/<th rowspan="2" colspan="1">품목/);assert.match(markup,/전해액/);assert.doesNotMatch(markup,/<script>/)
});

test('production series distinguishes sites and shows discrepancies with source references',()=>{
 const markup=js("v2Production({production_basis:'각 정기보고서 공시 기간 기준',production_series:[{year:'2025',production:[{branch:'전해액',product:'전해액',site:'국내',metric:'가동률',unit:'%',value:3.47,method:'공시',status:'검산 일치',calculated:3.47,report_scope:'CFS',evidence_ids:['D1']},{branch:'전해액',product:'전해액',site:'해외',metric:'가동률',unit:'%',value:10.19,method:'공시',status:'원문 수치 불일치',calculated:10.02,report_scope:'CFS',evidence_ids:['D2']}]}],evidence:{D1:{document_id:1},D2:{document_id:2}}})");
 assert.match(markup,/전해액 · 국내/);assert.match(markup,/전해액 · 해외/);assert.match(markup,/원문 수치 불일치/);assert.match(markup,/10.02/);assert.match(markup,/각 정기보고서 공시 기간 기준/);assert.match(markup,/source2/);
 js("state.route='v2-business';v2State.tabs['v2-business']='가동률'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['production']);
});

function preparationHarness(){
 const calls=[],waiters=[],timers=[],pollDelays=[],deadlines=new Map(),restores=[],saved=new Map();let timerId=0;
 let generation='server-one';
 const scope={value:'CFS'};
 const main={innerHTML:'',attrs:{},setAttribute(k,v){this.attrs[k]=v}};
 const state={route:'v2-business',company:'enchem',demo:false,companies:[]};
 const progress={active:new Set(),updates:[],seq:0,update(id,v){if(this.active.has(id))this.updates.push(v.activity)},hasJob(){return false},begin(){this.active.add(++this.seq);return this.seq},end(id){this.active.delete(id)}};
 const vmContext=vm.createContext({state,window:{CIProgress:progress},$:(s)=>s==='#main'?main:s==='#scope'?scope:null,
  nav(){},updateCompanySelect(){},sessionStorage:{getItem:k=>saved.get(k),setItem:(k,v)=>saved.set(k,v)},companyName:()=>state.company,heading:(t)=>t,panel:(t,b)=>t+b,empty:(t,b,btn)=>t+b+btn,esc,
  ctx:()=>({year:2025,quarter:4,period:'annual',scope:scope.value,as_of:'2026-12-23',demo:state.demo}),
  filingStartYear:()=>2021,qs:()=>'',setTimeout:(fn,ms)=>{const id=++timerId;if(ms===8*60*1000)deadlines.set(id,fn);else {timers.push(fn);pollDelays.push(ms)}return id},clearTimeout:id=>deadlines.delete(id),
  api:(path,body)=>{if(path.endsWith('/restore')){const id=path.split('/').at(-2);restores.push({id,generation});return Promise.resolve({company:{id,name:id},generation})}calls.push({path,body});return new Promise((resolve,reject)=>waiters.push({path,resolve,reject}))},
 });
 vm.runInContext(code,vmContext);
 const app=fs.readFileSync(new URL('../ci_studio/static/app.js',import.meta.url),'utf8');
 vm.runInContext(app.slice(app.indexOf('function rememberCompanyScope('),app.indexOf('function updateCompanySelect(')) + app.slice(app.indexOf('const restoringCompanies='),app.indexOf('function reportSectionOptions()')),vmContext);
 vm.runInContext("v2State.tabs['v2-business']='업황'; v2Shell=()=>'<nav>tabs</nav>';v2Page=async(status)=>'<nav>tabs</nav>'+status+'<section>결과 미확인</section>'",vmContext);
 const run=(src)=>vm.runInContext(src,vmContext);
 const tick=()=>new Promise(resolve=>setImmediate(resolve));
 const answer=async(path,result,fail=false)=>{await tick();const i=waiters.findIndex(w=>w.path===path);assert.ok(i>=0,'pending '+path);const w=waiters.splice(i,1)[0];fail?w.reject(result instanceof Error?result:Error(result)):w.resolve(result);await tick()};
 return {state,main,progress,calls,restores,scope,saved,pollDelays,setGeneration:v=>generation=v,run,tick,answer,deadlines,async expirePage(){const pending=[...deadlines.values()];assert.ok(pending.length);pending.at(-1)();await tick()},async pulse(){const timer=timers.shift();assert.ok(timer);timer();await tick()}};
}
test('industry renders no result or unconfirmed panel before the actual collection completes',async()=>{
 const h=preparationHarness(),render=h.run('render()');
 assert.match(h.main.innerHTML,/argus-inline-loading/);assert.doesNotMatch(h.main.innerHTML,/미확인/);
 assert.equal(h.main.attrs['aria-busy'],'true');
 await h.answer('/api/v2/prepare/industry',{status:'running',job_id:5});
 await h.pulse();
 await h.answer('/api/jobs/5',{status:'running'});
 assert.doesNotMatch(h.main.innerHTML,/미확인/);
 await h.pulse();
 await h.answer('/api/jobs/5',{status:'completed'});
 await render;
 assert.match(h.main.innerHTML,/결과 미확인/);assert.equal(h.main.attrs['aria-busy'],'false');assert.equal(h.progress.active.size,0);
});
test('summary waits for all sources and cached jobs do not duplicate',async()=>{
 const h=preparationHarness();h.state.route='v2-summary';
 const first=h.run('render()');
 await h.answer('/api/v2/prepare/business',{status:'completed'});
 await h.answer('/api/v2/prepare/market',{status:'running',job_id:6});
 await h.answer('/api/v2/prepare/debt',{status:'completed'});
 assert.doesNotMatch(h.main.innerHTML,/미확인/);
 const second=h.run('render()');await h.tick();
 assert.equal(h.calls.filter(c=>c.path.startsWith('/api/v2/prepare/')).length,3);
 await h.pulse();await h.answer('/api/jobs/6',{status:'partial'});
 await Promise.all([first,second]);assert.match(h.main.innerHTML,/일부 자료 미확인/);assert.equal(h.progress.active.size,0);
});
test('late collection from a previous company cannot overwrite the current screen',async()=>{
 const h=preparationHarness();
 const first=h.run('render()');await h.answer('/api/v2/prepare/industry',{status:'running',job_id:7});
 h.state.company='other';const second=h.run('render()');
 await h.answer('/api/v2/prepare/industry',{status:'completed'});await second;
 const html=h.main.innerHTML;
 await h.pulse();await h.answer('/api/jobs/7',{status:'partial'});await first;
 assert.equal(h.main.innerHTML,html);assert.doesNotMatch(html,/일부 자료 미확인/);
});
test('polling failure is not mistaken for missing data and offers retry',async()=>{
 const h=preparationHarness(),render=h.run('render()');
 await h.answer('/api/v2/prepare/industry',{status:'running',job_id:8});
 await h.pulse();await h.answer('/api/jobs/8','연결 실패',true);await render;
 assert.match(h.main.innerHTML,/자료 확인 실패/);assert.match(h.main.innerHTML,/다시 확인/);assert.doesNotMatch(h.main.innerHTML,/미확인/);
 const retry=h.run('render({refresh:true})');
 await h.answer('/api/v2/prepare/industry?refresh=true',{status:'completed'});await retry;
 assert.match(h.main.innerHTML,/결과 미확인/);
});
test('manual collection keeps result hidden even when the dialog is minimized',async()=>{
 const h=preparationHarness();h.state.collection={company_id:'enchem',status:'running'};
 await h.run('render()');assert.match(h.main.innerHTML,/공시 수집 중/);assert.doesNotMatch(h.main.innerHTML,/미확인/);assert.equal(h.calls.length,0);
 h.state.collection.status='unverified';await h.run('render()');assert.match(h.main.innerHTML,/수집 상태 확인 실패/);assert.doesNotMatch(h.main.innerHTML,/미확인/);
});

test('ownership tab requests preparation before graph rendering',()=>{
 js("state.route='v2-business';v2State.tabs['v2-business']='지분구조'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['ownership']);
});
test('ownership diagram includes only explicit edges; unknown consolidated entities remain unlinked',()=>{
 const c=vm.createContext({esc});
 vm.runInContext(fs.readFileSync(new URL('../ci_studio/static/ownership-ui.js',import.meta.url),'utf8'),c);
 const result=vm.runInContext(`ownershipLayout({company:'<Root>'},{date:'2025-12-31',shareholders:[{name:'A',relationship:'본인',stock:'보통주',ratio:51}],investments:[{name:'Direct',relationship:'타법인 출자',ratio:100}],indirect:[{name:'Indirect',owner:'Direct',ratio:80}],unlinked:[{name:'Unknown',relationship:'연결대상 종속회사',ratio:70}]},true)`,c);
 assert.match(result.svg,/&lt;Root&gt;/);assert.doesNotMatch(result.svg,/<Root>/);
 assert.match(result.svg,/51%/);assert.match(result.svg,/100%/);assert.match(result.svg,/80%/);assert.match(result.svg,/70%\*/);
 assert.match(result.svg,/보유주체 미확인/);assert.match(result.svg,/stroke-dasharray/);
 assert.equal((result.svg.match(/stroke-width="1.25"/g)||[]).length,3);
 assert.equal(result.nodes.length,5);assert.match(result.svg,/#191f29/);
});

test('ownership PNG uses a CSP-permitted Unicode data image and downloads the selected period',async()=>{
 const source=fs.readFileSync(new URL('../ci_studio/static/ownership-ui.js',import.meta.url),'utf8');
 const server=fs.readFileSync(new URL('../ci_studio/app.py',import.meta.url),'utf8');
 const imagePolicy=server.match(/img-src ([^;]+);/)[1];
 assert.match(imagePolicy,/data:/);assert.doesNotMatch(imagePolicy,/blob:/);
 let decoded,draw,downloaded,canvas,loaded;
 const urls=new Map();
 class TestImage{
  set src(value){
   // Model the production browser's img-src enforcement.
   assert.ok(value.startsWith('data:image/svg+xml;charset=utf-8,'));
   decoded=decodeURIComponent(value.split(',')[1]);
   this.naturalWidth=988;this.naturalHeight=2660;
   loaded=()=>this.onload();
  }
 }
 const document={documentElement:{dataset:{theme:'dark'}},addEventListener(){},
  body:{append(){}},createElement(tag){
   if(tag==='canvas'){canvas={width:0,height:0,getContext:()=>({drawImage:(...args)=>{draw=args}}),
     toBlob:(fn,mime)=>{assert.equal(mime,'image/png');fn(new Blob(['png'],{type:mime}))}};return canvas}
   assert.equal(tag,'a');return {click(){downloaded={filename:this.download,blob:urls.get(this.href)}},remove(){}}
  }};
 const c=vm.createContext({esc,document,Image:TestImage,Blob,URL:{createObjectURL(blob){const url='blob:test:'+urls.size;urls.set(url,blob);return url},revokeObjectURL(){}},setTimeout(){}});
 vm.runInContext(source,c);
 vm.runInContext(`ownershipUI.data={company:'엔켐 & 회사',periods:[{date:'2026-09-30',shareholders:[{name:'주주 & 회사',stock:'보통주',relationship:'본인',ratio:50}],investments:Array.from({length:27},(_,i)=>({name:'자회사 '+i,ratio:100,relationship:'직접 출자'})),indirect:[],unlinked:[]}]};ownershipUI.date='2026-09-30'`,c);
 const pending=vm.runInContext("ownershipExport('png')",c);
 assert.match(decoded,/엔켐 &amp; 회사/);assert.match(decoded,/주주 &amp; 회사/);assert.match(decoded,/자회사 26/);
 // Period selection changes during rasterization must not rename the image.
 vm.runInContext("ownershipUI.date='2025-12-31'",c);
 loaded();await pending;
 assert.equal(downloaded.filename,'ARGUS_엔켐 & 회사_2026-09-30.png');
 assert.equal(downloaded.blob.type,'image/png');assert.equal(draw[3],canvas.width);assert.equal(draw[4],canvas.height);
 assert.ok(canvas.width*canvas.height<=16e6+10000);assert.ok(canvas.width<=8192&&canvas.height<=8192);
});

test('ownership diagram does not attach a dated or aggregate reference to the company',()=>{
 const c=vm.createContext({esc});
 vm.runInContext(fs.readFileSync(new URL('../ci_studio/static/ownership-ui.js',import.meta.url),'utf8'),c);
 const result=vm.runInContext(`ownershipLayout({company:'회사'},{date:'2026-09-30',
 shareholders:[{name:'A',relationship:'본인',ratio:25},{name:'B',relationship:'5% 이상 주주',ratio:8}],
 investments:[],indirect:[],unlinked:[],supplementary_shareholders:[{name:'B',record_date:'2026-09-30',ratio:8},{name:'C',record_date:'2025-12-31',ratio:10,relationship:'5% 이상 주주'}],
 minority_shareholders:[{name:'소액주주(공시 집계)',ratio:67,record_date:'2025-12-31',relationship:'소액주주 집계'}]},false)`,c);
 assert.equal((result.svg.match(/stroke-width="1.25"/g)||[]).length,2);
 assert.equal(result.nodes.length,5);
 assert.match(result.svg,/별도 기준일 · 소액주주 집계/);assert.match(result.svg,/67%/);
 assert.match(result.svg,/stroke-dasharray/);
});

test('debt dashboard renders missing data honestly and escapes disclosures',()=>{
 vm.runInContext(fs.readFileSync(new URL('../ci_studio/static/debt-ui.js',import.meta.url),'utf8'),ctx);
 ctx.badge=(label,cls)=>esc(label);
 const markup=js(`debtPanel({as_of:'2026-11-16',grade:'심각',cash:{cash:96000000,current_ratio:26.4},bands:[{days:30,due:25000000000,coverage:.384,cash_gap:24904000000}],instruments:[],scheduled:[],signals:[{level:'심각',title:'<script>',source_ids:[1]}],coverage:{count:0,terms:0,put_known:0},limitations:[]})`);
 assert.match(markup,/250억 원/);assert.match(markup,/0.384%/);assert.match(markup,/&lt;script&gt;/);assert.doesNotMatch(markup,/<script>|NaN/);
});


test('dynamic liquidity shows an unavailable whole-company gap and genuine input controls',()=>{
 vm.runInContext(fs.readFileSync(new URL('../ci_studio/static/debt-ui.js',import.meta.url),'utf8'),ctx);
 ctx.badge=(label,cls)=>esc(label);
 const markup=js("liquidityPanel({settings:{cfo_decline:30},summary:{partial_gap_30:0},scenarios:[],partial:{reason:'미확인'},source_ids:[],assets:[]})");
 assert.match(markup,/전체 30일 자금 부족액/);assert.match(markup,/산출 불가/);
 assert.match(markup,/30일 확인분 현금 부족액/);assert.match(markup,/0억 원/);
 assert.match(markup,/data-v2="liquidity-run"/);assert.doesNotMatch(markup,/NaN|Infinity/);
 js("state.route='v2-fundamental';v2State.tabs['v2-fundamental']='유동성 갭'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['debt']);
});

test('financial risk and debt repayment are independent sidebar destinations',()=>{
 const app=fs.readFileSync(new URL('../ci_studio/static/app.js',import.meta.url),'utf8');
 const elements={'#nav':{innerHTML:''},'#crumb':{textContent:''},'#filing-years-control':{classList:{toggle(){}}}};
 const c=vm.createContext({$:s=>elements[s],esc,state:{route:'risk'}});
 vm.runInContext(app.slice(app.indexOf('const menus='),app.indexOf('function ctx()')),c);
 vm.runInContext('nav()',c);
 assert.match(elements['#nav'].innerHTML,/class="nav-item active" data-route="risk" aria-label="재무위험" aria-current="page"/);
 assert.match(elements['#nav'].innerHTML,/class="nav-item " data-route="v2-debt" aria-label="채무상환"/);
 assert.equal(elements['#crumb'].textContent,'재무위험');
 vm.runInContext("state.route='v2-debt';nav()",c);
 assert.match(elements['#nav'].innerHTML,/class="nav-item active" data-route="v2-debt" aria-label="채무상환" aria-current="page"/);
 assert.match(elements['#nav'].innerHTML,/class="nav-item " data-route="risk" aria-label="재무위험"/);
 assert.equal(elements['#crumb'].textContent,'채무상환');
 assert.equal((elements['#nav'].innerHTML.match(/aria-current="page"/g)||[]).length,1);
 assert.match(app,/heading\('재무위험',dateLabel,actions\)/);
 assert.equal(js("V2_NAMES['v2-debt']"),'채무상환');
});

test('real business and geography pie charts render legends without undefined variable',()=>{
 const svg=js("v2Chart(['제품 A','제품 B'],[{name:'매출 비중',unit:'%',values:[75,25]}],'사업부문','pie')");
 assert.match(svg,/제품 A/);assert.match(svg,/75%/);assert.match(svg,/제품 B/);assert.match(svg,/25%/);
 const markup=js("v2BusinessGroup({business:[{key:'geography',label:'지역별 매출',years:[{year:2025,rows:[{name:'국내',revenue:{value:750000000},share:75},{name:'해외',revenue:{value:250000000},share:25}],joined:false,total:{value:1000000000}}]}],evidence:{}},'geography')");
 assert.match(markup,/지역별 매출 매출액 비중/);assert.match(markup,/국내/);assert.match(markup,/해외/);
});

test('missing job after redeploy is reconnected using its original context',async()=>{
 const h=preparationHarness(),render=h.run('render()');
 await h.answer('/api/v2/prepare/industry',{status:'running',job_id:8,operation:'original',started_at:'one'});
 await h.pulse();
 const lost=Error('수집 작업을 찾지 못했습니다');lost.status=404;
 await h.answer('/api/jobs/8',lost,true);
 await h.answer('/api/v2/prepare/industry',{status:'running',job_id:9,operation:'original',started_at:'two'});
 assert.doesNotMatch(h.main.innerHTML,/미확인/);
 await h.pulse();
 // Reused numeric ID must not accept an unrelated completed job.
 await h.answer('/api/jobs/9',{status:'completed',operation:'other',started_at:'two'});
 await h.answer('/api/v2/prepare/industry',{status:'completed',job_id:10});
 await render;
 assert.match(h.main.innerHTML,/결과 미확인/);assert.equal(h.progress.active.size,0);
 assert.deepEqual(h.calls.filter(c=>c.path==='/api/v2/prepare/industry').map(c=>c.body),[h.calls[0].body,h.calls[0].body,h.calls[0].body]);
});

test('separate-scope selection survives menu navigation and server replacement; preparation is recollected only once',async()=>{
 const h=preparationHarness();
 h.state.company='dart-01027828';h.scope.value='OFS';
 h.run('rememberCompanyScope()');
 const first=h.run('render()');
 await h.answer('/api/v2/prepare/industry',{status:'completed'});
 await first;
 assert.equal(h.saved.get('ci-scope:dart-01027828'),'OFS');
 assert.equal(h.calls[0].body.scope,'OFS');
 h.scope.value='CFS';h.run('applyCompanyScope()');assert.equal(h.scope.value,'OFS');
 h.state.route='v2-summary';h.setGeneration('server-two');
 const second=h.run('render()');
 await h.answer('/api/v2/prepare/business',{status:'completed'});
 await h.answer('/api/v2/prepare/market',{status:'completed'});
 await h.answer('/api/v2/prepare/debt',{status:'completed'});
 await second;
 h.state.route='v2-business';
 const third=h.run('render()');
 await h.answer('/api/v2/prepare/industry',{status:'completed'});
 await third;
 const before=h.calls.length;
 await h.run('render()');
 assert.equal(h.calls.length,before);
 assert.ok(h.calls.filter(c=>c.path.startsWith('/api/v2/prepare/')).every(c=>c.body.scope==='OFS'));
 assert.doesNotMatch(h.main.innerHTML,/자료 확인 실패/);
});
test('server change during reading causes exactly one fresh preflight and collection',async()=>{
 const h=preparationHarness();h.scope.value='OFS';h.state.company='dart-01027828';
 let reads=0;h.run("v2Page=async()=>api('/api/fixture/result')");
 const render=h.run('render()');
 await h.answer('/api/v2/prepare/industry',{status:'completed'});
 h.setGeneration('server-two');
 const error=Error('서버가 다시 시작되었습니다');error.code='server_changed';
 await h.answer('/api/fixture/result',error,true);
 await h.answer('/api/v2/prepare/industry',{status:'completed'});
 await h.answer('/api/fixture/result','<section>정상 실적</section>');
 await render;
 assert.match(h.main.innerHTML,/정상 실적/);assert.equal(h.restores.length,2);
 assert.equal(h.calls.filter(c=>c.path==='/api/v2/prepare/industry').length,2);
});
test('summary retains confirmed financial data when one independent source rejects',async()=>{
 const h=preparationHarness();h.state.route='v2-summary';
 const render=h.run('render()');
 await h.answer('/api/v2/prepare/business',{status:'completed'});
 await h.answer('/api/v2/prepare/market',{status:'completed'});
 await h.answer('/api/v2/prepare/debt','일시 오류',true);
 await render;
 assert.match(h.main.innerHTML,/채무상환·공시 위험 수집 확인 실패/);
 assert.match(h.main.innerHTML,/결과 미확인/);
 assert.doesNotMatch(h.main.innerHTML,/요청을 완료하지 못했습니다/);
});

test('retired research workforce tab falls back to normal collection in both menus',()=>{
 js("state.route='v2-business';v2State.tabs['v2-business']='연구인력'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['business']);
 js("state.route='v2-people';v2State.tabs['v2-people']='연구인력'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['staff-employees']);
});
test('research workforce UI separates official zero, estimates, scenario, and missing',()=>{
 ctx.badge=(t)=>esc(t);ctx.state.company='a';ctx.state.companies=[{id:'a',name:'A'},{id:'b',name:'<script>'}];
 ctx.rdData={scope:'OFS',points:[
  {year:2022,value:0,status:'공시',scope:'OFS',as_of:'2022-12-31',method:'원문',source_ids:[1]},
  {year:2023,value:55,status:'추정',scope:'OFS',lower:50,upper:60,method:'과거 인당 연구개발비',samples:[{name:'<script>',year:2022,headcount:40,cost:10000000000,rate:250000000}],source_ids:[1,2]},
  {year:2024,value:60,status:'시나리오',scope:'OFS',method:'급여 대용치',caution:'가정치',source_ids:[3]},
  {year:2025,value:null,status:'미확인',scope:'OFS',method:'자료 미확인',source_ids:[]}
 ],peers:[],note:'공시 구분'};
 const html=js('researchWorkforcePanel(rdData)');
 assert.match(html,/공시 · 별도/);assert.match(html,/추정 · 별도/);assert.match(html,/시나리오 · 별도/);
 assert.match(html,/0명/);assert.match(html,/50~60명/);assert.match(html,/미확인/);
 assert.match(html,/source1/);assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<script>|NaN|undefined명/);
 assert.match(html,/산출 근거 및 출처/);
});

function axisHarness(){
 const app=fs.readFileSync(new URL('../ci_studio/static/app.js',import.meta.url),'utf8');
 const realNum=(v,d=1)=>Number(v).toLocaleString('ko-KR',{maximumFractionDigits:d});
 const sandbox=vm.createContext({colors:['#1557e8','#222'],esc,num:realNum,empty:(a,b)=>a+' '+b});
 vm.runInContext(code,sandbox);
 vm.runInContext(app.slice(app.indexOf('function chart('),app.indexOf('function showModal(')),sandbox);
 return src=>vm.runInContext(src,sandbox);
}
function axisTicks(markup){
 return [...markup.matchAll(/<text class="axis-tick" data-axis="([^"]+)" x="([^"]+)" y="([^"]+)" text-anchor="([^"]+)">([^<]+)<\/text>/g)].map(([,axis,x,y,anchor,label])=>({axis,x:+x,y:+y,anchor,label}));
}
function assertTickBounds(markup){
 const width=+markup.match(/viewBox="0 0 (\d+) \d+"/)[1];
 const ticks=axisTicks(markup);
 assert.ok(ticks.length>=5);
 // Conservative bounding width for 12px SVG text, including digit grouping.
 for(const t of ticks){
  const labelWidth=[...t.label].reduce((w,c)=>w+(/[,.]/.test(c)?6:10),0);
  const left=t.x-(t.anchor==='end'?labelWidth:t.anchor==='middle'?labelWidth/2:0);
  const right=t.x+(t.anchor==='start'?labelWidth:t.anchor==='middle'?labelWidth/2:0);
  assert.ok(left>=0 && right<=width,`${t.axis}: ${t.label} is outside the SVG`);
 }
 return ticks;
}
test('large executive compensation ticks show all leading digits and preserve ascending scale',()=>{
 const run=axisHarness();
 const markup=run("v2Chart(['2021','2022','2023','2024','2025'],[{name:'임원 급여총액',unit:'API 금액',values:[37856000000,34400000000,36500000000,35400000000,37000000000]}],'임원 급여총액','bar')");
 const ticks=assertTickBounds(markup);
 assert.deepEqual(ticks.map(t=>t.label),['0','9,464,000,000','18,928,000,000','28,392,000,000','37,856,000,000']);
 assert.ok(ticks.every((t,i)=>i===0||t.y<ticks[i-1].y));
 assert.match(markup,/<title>임원 급여총액 2021: 37,856,000,000 API 금액<\/title>/);
 const rects=[...markup.matchAll(/<rect x="[^"]+" y="([^"]+)" width="[^"]+" height="([^"]+)"/g)];
 assert.equal(rects.length,5);
 assert.ok(rects.every(r=>Math.abs(+r[1]+ +r[2]-(ticks[0].y-4))<1e-6));
});
test('dual-axis financial ticks fit both margins for large positive and negative numbers',()=>{
 const run=axisHarness();
 const markup=run("v2Chart(['2024','2025'],[{name:'자산',unit:'A',values:[-123456789012,234567890123]},{name:'부채',unit:'B',values:[-987654321012,876543210123]}],'dual','bar')");
 const ticks=assertTickBounds(markup);
 assert.deepEqual(ticks.filter(t=>t.axis==='left').map(t=>t.label).filter((_,i)=>i===0||i===4),['-123,456,789,012','234,567,890,123']);
 assert.deepEqual(ticks.filter(t=>t.axis==='right').map(t=>t.label).filter((_,i)=>i===0||i===4),['-987,654,321,012','876,543,210,123']);
});
test('scatter numeric axes fit long labels and legacy charts share the safe margin',()=>{
 const run=axisHarness();
 const scatter=run("v2Chart(['2024','2025'],[{name:'X',unit:'A',values:[123456789012,234567890123]},{name:'Y',unit:'B',values:[-987654321012,876543210123]}],'scatter','scatter')");
 const ticks=assertTickBounds(scatter);
 assert.equal(ticks.filter(t=>t.axis==='bottom').length,5);
 assert.equal(ticks.filter(t=>t.axis==='left').length,5);
 const legacy=run("chart(['2024','2025'],[{name:'금액',values:[-123456789012,37856000000]}],'legacy','원','bar')");
 const oldTicks=assertTickBounds(legacy);
 assert.equal(oldTicks[0].label,'-123,456,789,012');
 assert.equal(oldTicks.at(-1).label,'37,856,000,000');
});


test('page deadline removes both loading indicators and ignores a late result',async()=>{
 const h=preparationHarness();const rendered=h.run('render()');
 await h.answer('/api/v2/prepare/industry',{status:'running',job_id:61});
 await h.expirePage();await rendered;
 assert.match(h.main.innerHTML,/화면 대기 시간이 초과/);
 assert.match(h.main.innerHTML,/다시 확인/);
 assert.equal(h.main.attrs['aria-busy'],'false');assert.equal(h.progress.active.size,0);
 const timeoutHtml=h.main.innerHTML;
 await h.pulse();await h.answer('/api/jobs/61',{status:'completed'});
 assert.equal(h.main.innerHTML,timeoutHtml);
 assert.equal(h.deadlines.size,0);
});
test('a rendering setup failure clears an existing inline loading state',async()=>{
 const h=preparationHarness();h.main.setAttribute('aria-busy','true');
 h.run("v2Shell=()=>{throw Error('화면 초기화 실패')}");
 await h.run('render()');
 assert.match(h.main.innerHTML,/화면 초기화 실패/);
 assert.equal(h.main.attrs['aria-busy'],'false');assert.equal(h.progress.active.size,0);
});


test('long Korean category labels stay in their own axis slots and preserve complete names',()=>{
 const labels=['RY KFT (주)엔켐','오랫동안성장하는아주긴회사주식회사','차세대모빌리티기업가치투자펀드','<script>삼성전자</script>','긴이름의기업투자조합'];ctx.longLabels=labels;
 const markup=js("chartCategoryLabels(longLabels,i=>80+i*90,500,280)");
 assert.match(markup,/…/);assert.match(markup,/차세대모빌리티기업가치투자펀드/);assert.doesNotMatch(markup,/<script>/);
 const positions=[...markup.matchAll(/<text class="axis-category" x="([\d.]+)"[^>]*><title>.*?<\/title>(.*?)<\/text>/g)].map(m=>({x:Number(m[1]),label:m[2]}));
 for(let i=1;i<positions.length;i++){
  const a=positions[i-1],b=positions[i];ctx.aLabel=a.label;ctx.bLabel=b.label;
  assert.ok(js('chartCategoryWidth(aLabel)+chartCategoryWidth(bLabel)')/2<=b.x-a.x);
 }
});
test('dense category labels are sampled evenly without adjacent final label',()=>{
 const markup=js("chartCategoryLabels(Array.from({length:43},(_,i)=>String(i)),i=>80+i*10,540,280)");
 const positions=[...markup.matchAll(/<text class="axis-category" x="([\d.]+)"/g)].map(m=>Number(m[1]));
 assert.equal(positions[0],80);assert.equal(positions.at(-1),500);
 assert.ok(positions.every((x,i)=>!i||x-positions[i-1]>=60));
});

test('research imported data are separate from company series; CSV includes selected company',()=>{
 ctx.state.company='a';ctx.state.companies=[{id:'a',name:'A'}];ctx.state.demo=false;
 ctx.registeredRD={scope:'OFS',points:[{year:2024,value:null,registered:[{as_of:'2024-12-31',coverage:'연구소',institute:'<Lab>',total:7,dedicated:5,assistant:2,student:0,public_date:'2025-12-01',source:'공식 사이트',document_id:99}]}]};
 const html=js('researchRegisteredPanel(registeredRD)');
 assert.match(html,/&lt;Lab&gt;/);assert.match(html,/7명/);assert.match(html,/0명/);assert.match(html,/CSV 양식/);assert.match(html,/법인전체/);
 assert.doesNotMatch(html,/<Lab>/);
 const csv=js("researchCsvTemplate('A, B')");
 assert.ok(csv.startsWith('\uFEFF회사명'));assert.match(csv,/"A, B","연구소"/);
});

test('fast jobs poll promptly and long jobs return to the prior bounded cadence',async()=>{
 const h=preparationHarness(),render=h.run('render()');
 await h.answer('/api/v2/prepare/industry',{status:'running',job_id:42});
 assert.deepEqual(h.pollDelays,[1000]);
 await h.pulse();await h.answer('/api/jobs/42',{status:'running'});
 assert.deepEqual(h.pollDelays,[1000,2000]);
 await h.pulse();await h.answer('/api/jobs/42',{status:'running'});
 assert.deepEqual(h.pollDelays,[1000,2000,3500]);
 await h.pulse();await h.answer('/api/jobs/42',{status:'completed'});
 await render;
 assert.equal(h.progress.active.size,0);
});

test('fatal server replacement releases summary before unrelated pending work settles',async()=>{
 const h=preparationHarness();
 h.run("v2PrepareRequest=kind=>kind==='market'?Promise.reject(Object.assign(Error('서버 재시작'),{code:'server_changed'})):new Promise(()=>{})");
 await assert.rejects(h.run("v2AutoPrepare(false,v2Context(),['business','market','debt'])"),e=>e.code==='server_changed');
});

test('existing job poll displays verified stages and shared jobs preserve the current view',async()=>{
 const h=preparationHarness();
 const first=h.run('render()');
 await h.answer('/api/v2/prepare/industry',{status:'running',job_id:81});
 await h.pulse();
 await h.answer('/api/jobs/81',{status:'running',progress:[{track:'industry',label:'공식 산업 자료 조회 중',period:'2025년'}]});
 assert.ok(h.progress.updates.some(rows=>rows?.some(r=>r.text==='2025년 · 공식 산업 자료 조회 중')));
 const second=h.run('render()');await h.tick();
 assert.equal(h.calls.filter(c=>c.path==='/api/v2/prepare/industry').length,1);
 assert.ok(h.progress.updates.at(-1).some(r=>r.text==='2025년 · 공식 산업 자료 조회 중'));
 await h.pulse();await h.answer('/api/jobs/81',{status:'partial'});
 await Promise.all([first,second]);
 assert.ok(h.progress.updates.some(rows=>rows?.some(r=>r.state==='review')));
 assert.equal(h.progress.active.size,0);
 assert.equal(h.calls.filter(c=>c.path==='/api/jobs/81').length,2);
});

test('all XY scatter charts connect actual observations in period order behind their markers',()=>{
 const run=axisHarness();
 for(const title of ['ROE–PBR','EPS Growth–PER','다른 지표']){
  const markup=run(`v2Chart(['2021','2022','2023','2024','2025'],[{name:'X',unit:'%',values:[8,1,null,5,0]},{name:'Y',unit:'배',values:[2,6,4,NaN,1]}],${JSON.stringify(title)},'scatter')`);
  const points=[...markup.matchAll(/<circle cx="([^"]+)" cy="([^"]+)" r="6"/g)].map(([,x,y])=>x+' '+y);
  assert.equal(points.length,3);
  const trajectory=markup.match(/<path class="scatter-trajectory" d="([^"]+)"[^>]*>/);
  assert.ok(trajectory);
  assert.equal(trajectory[1],'M'+points[0]+' L'+points[1]+' L'+points[2]);
  assert.ok(markup.indexOf('scatter-trajectory')<markup.indexOf('<circle'));
  assert.match(trajectory[0],/stroke-width="2"/);
  assert.match(trajectory[0],/stroke-dasharray="2 5"/);
  assert.match(markup,/2021: X 8 \/ Y 2/);
  assert.match(markup,/2022: X 1 \/ Y 6/);
  assert.match(markup,/2025: X 0 \/ Y 1/);
  assert.doesNotMatch(markup,/2023:|2024:|NaN/);
  assert.match(markup,/확인된 기간순 연결/);
 }
});
test('a single scatter observation stays a dot and missing data never creates fake points',()=>{
 const run=axisHarness();
 const single=run("v2Chart(['2024','2025'],[{name:'X',unit:'%',values:[1,null]},{name:'Y',unit:'배',values:[2,4]}],'scatter','scatter')");
 assert.equal((single.match(/<circle /g)||[]).length,1);
 assert.doesNotMatch(single,/scatter-trajectory/);
 const missing=run("v2Chart(['2024','2025'],[{name:'X',unit:'%',values:[1,null]},{name:'Y',unit:'배',values:[null,4]}],'scatter','scatter')");
 assert.match(missing,/수치 미확인/);
 assert.doesNotMatch(missing,/<circle|scatter-trajectory/);
});

test('all time-series renderers connect observed points even across a gap or unverified comparison',()=>{
 const run=axisHarness();
 for(const expression of [
  "v2Chart(['2021','2022','2023','2024','2025'],[{name:'실적',unit:'억원',values:[3,null,5,0,6],breaks:[false,false,false,true,false]}],'추이','line')",
  "chart(['2021','2022','2023','2024','2025'],[{name:'실적',values:[3,null,5,0,6],breaks:[false,false,false,true,false]}],'추이','억원','line')"
 ]){
  const markup=run(expression);
  const points=[...markup.matchAll(/<circle cx="([^"]+)" cy="([^"]+)" /g)].map(([,x,y])=>x+' '+y);
  assert.equal(points.length,4);
  const normal=markup.match(/class="series-confirmed" d="([^"]+)"/)[1];
  const caution=markup.match(/class="series-caution" d="([^"]+)"/)[1];
  assert.equal(normal,'M'+points[0]+' M'+points[1]+' M'+points[2]+' L'+points[3]+' ');
  assert.equal(caution,'M'+points[0]+' L'+points[1]+' M'+points[1]+' L'+points[2]+' ');
  assert.match(markup,/점선: 결측·비교 주의/);
  assert.match(markup,/class="series-caution"[^>]*stroke-dasharray="2 5"/);
  assert.doesNotMatch(markup,/class="series-confirmed"[^>]*stroke-dasharray/);
  assert.doesNotMatch(markup,/실적 2022:|NaN|Infinity/);
 }
});

test('business trends connect unique similar labels with dotted reference lines without changing values',()=>{
 const makeRow=(name,value,share)=>({name,revenue:{value:value*1e8},share});
 ctx.businessTrendFixture={business:[{key:'segment',label:'영업부문',years:[
  {year:2021,rows:[makeRow('반도체소재',630,63),makeRow('디스플레이소재',170,17),makeRow('2차전지소재등',200,20)],joined:false,total:{value:1000e8}},
  {year:2022,rows:[makeRow('반도체소재',650,65),makeRow('디스플레이소재',150,15),makeRow('2차전지소재외',200,20)],joined:false,total:{value:1000e8}},
  {year:2023,rows:[makeRow('반도체',700,70),makeRow('디스플레이',100,10),makeRow('2차전지외',200,20)],joined:false,total:{value:1000e8}},
  {year:2024,rows:[makeRow('반도체',750,75),makeRow('디스플레이',120,12),makeRow('2차전지외',130,13)],joined:false,total:{value:1000e8}},
  {year:2025,rows:[makeRow('반도체',800,80),makeRow('디스플레이',100,10),makeRow('2차전지외',100,10)],joined:true,total:{value:1000e8}}
 ]}],evidence:{}};
 js("v2State.category=''");
 const markup=js("v2BusinessGroup(businessTrendFixture,'segment')");
 for(const title of ['영업부문 매출액 추이','영업부문 매출액 비중 추이']){
  const card=markup.split('<h3>'+title+'</h3>')[1].split('</section>')[0];
  assert.match(card,/class="series-caution"/);
  assert.match(card,/class="series-confirmed"/);
  assert.equal((card.match(/<circle /g)||[]).length,15);
  const links=[...card.matchAll(/<path class="series-name-reference" d="M([^"]+) L([^"]+)"[^>]*>/g)];
  const points=new Set([...card.matchAll(/<circle cx="([^"]+)" cy="([^"]+)"/g)].map(([,x,y])=>x+' '+y));
  assert.equal(links.length,4);
  for(const [tag,a,b] of links){assert.ok(points.has(a)&&points.has(b));assert.match(tag,/stroke-dasharray="2 5"/)}
  assert.match(card,/반도체소재 → 반도체/);
  assert.match(card,/디스플레이소재 → 디스플레이/);
  assert.match(card,/2차전지소재등 → 2차전지소재외/);
  assert.match(card,/2차전지소재외 → 2차전지외/);
  assert.match(card,/점선: 명칭 유사·동일 분류 미확인/);
  assert.match(card,/반도체소재 2021:/);
  assert.match(card,/반도체소재 2022:/);
  assert.doesNotMatch(card,/반도체소재 2023:|반도체 2022:/);
 }
 const bars=markup.split('<h3>영업부문 매출액 합계</h3>')[1].split('</section>')[0];
 assert.doesNotMatch(bars,/series-caution|series-confirmed|series-name-reference/);
});


test('reference links reject ambiguous candidates, different bases, unrelated categories and gaps',()=>{
 const run=axisHarness();
 for(const expression of [
  "[{year:2021,rows:[{name:'전자소재'},{name:'전자사업'}]},{year:2022,rows:[{name:'전자'}]}]",
  "[{year:2021,rows:[{name:'전자소재'}]},{year:2022,rows:[{name:'전자'},{name:'전자사업'}]}]",
  "[{year:2021,rows:[{name:'전자소재외'}]},{year:2022,rows:[{name:'전자'}]}]",
  "[{year:2021,basis:'외부매출',rows:[{name:'전자소재'}]},{year:2022,basis:'총매출',rows:[{name:'전자'}]}]",
  "[{year:2021,rows:[{name:'전자소재'}]},{year:2022,rows:[{name:'바이오'}]}]",
  "[{year:2021,rows:[{name:'전자소재'}]},{year:2023,rows:[{name:'전자'}]}]"
 ])assert.equal(run('chartBusinessNameLinks('+expression+').size'),0);
 const legacy=run("chart(['2021','2022'],[{name:'전자소재',values:['12',null]},{name:'전자',values:[null,'16'],referenceLinks:[{fromName:'전자소재',fromIndex:0,toIndex:1}]}],'사업별 추이','억원')");
 assert.match(legacy,/class="series-name-reference"[^>]*stroke-dasharray="2 5"/);
 assert.equal((legacy.match(/<circle /g)||[]).length,2);
 const absent=run("v2Chart(['2021','2022'],[{name:'전자소재',unit:'억원',values:[null,null]},{name:'전자',unit:'억원',values:[null,16],referenceLinks:[{fromName:'전자소재',fromIndex:0,toIndex:1}]}],'사업별 추이')");
 assert.doesNotMatch(absent,/series-name-reference|명칭 유사/);
 const separateUnits=run("v2Chart(['2021','2022'],[{name:'전자소재',unit:'억원',values:[12,null]},{name:'전자',unit:'%',values:[null,16],referenceLinks:[{fromName:'전자소재',fromIndex:0,toIndex:1}]}],'사업별 추이')");
 assert.doesNotMatch(separateUnits,/series-name-reference/);
});
