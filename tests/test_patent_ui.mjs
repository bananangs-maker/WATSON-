import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const patent=fs.readFileSync(new URL('../ci_studio/static/patent-ui.js',import.meta.url),'utf8');
const v2=fs.readFileSync(new URL('../ci_studio/static/v2.js',import.meta.url),'utf8');
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ctx=vm.createContext({esc,num:(x)=>String(x),empty:(a,b)=>a+' '+b,table:(h,r,raw=false)=>h.map(esc).join(' ')+r.map(row=>row.map(raw?v=>v:esc).join(' ')).join(' '),panel:(t,b,a='')=>t+b+a,badge:(x)=>esc(x),uiMetrics:r=>r.flat().map(esc).join(' '),uiSearchList:(id,q,items,renderer)=>items.map(renderer).join(''),state:{route:'v2-patents',company:'a',companies:[{id:'a',name:'A'},{id:'b',name:'B'}]}, v2Card:(...args)=>esc(args[0]), colors:['#1557e8']});
vm.runInContext(patent,ctx);
function js(s){return vm.runInContext(s,ctx)}
const company={id:'a',name:'예시',complete:false,has_snapshot:true,known_count:1,related_count:1,annual:[{year:2025,known:1,related:1,registered:0}],categories:{'정제·분리':1,미분류:0},statuses:{공개:1},signals:[],names:['예시'],rows:[{title:'<script>alert(1)</script>',application_number:'1020250000001',applicant:'예시',abstract:'<iframe>',filed:'2025-01-01',status:'공개',matches:{'정제·분리':['고순도']},ipc:['B01D']}],omitted:0};
test('partial source counts are lower bounds, no percentages',()=>{
 ctx.data={company,peers:[],rules:[{name:'정제·분리'}],configured:true,start_year:2025,year:2025,as_of:'2026-12-28'};
 const markup=js('patentHeatmap(data)');assert.match(markup,/≥ 1건/);assert.doesNotMatch(markup,/1건 · 100%/);
});
test('unknown is not zero, exact zero remains zero',()=>{
 assert.equal(js('patentCount({complete:false},null)'),'미확인');
 assert.equal(js('patentCount({complete:true},0)'),'0건');
});
test('patent abstracts and titles are escaped and evidence keywords retained',()=>{
 ctx.company=company;const markup=js('patentDocumentCards(company)');
 assert.match(markup,/&lt;script&gt;/);assert.doesNotMatch(markup,/<script>|<iframe>/);assert.match(markup,/고순도/);
});
test('patent route auto-prepares and only production facility collection remains available',async()=>{
 // Run v2 script in a fresh VM: no dashboard side effects.
 const calls=[];const ux=vm.createContext({state:{route:'v2-patents'},api:async(path,body)=>{calls.push([path,body]);return {job_id:1}}});
 vm.runInContext(v2,ux);
 assert.deepEqual(Array.from(vm.runInContext('v2PrepareKind()',ux)),['patents']);
 vm.runInContext("v2Context=()=>({company_id:'a'}); v2WaitJob=async()=>{};",ux);
 await vm.runInContext("v2Action({disabled:true,dataset:{v2:'public-collect',value:'profile'}})",ux);
 assert.equal(calls.length,0);
 await vm.runInContext("v2Action({dataset:{v2:'public-collect',value:'factories'}})",ux);
 assert.equal(calls[0][0],'/api/v2/public-data/collect/factories');
});

test('patent preparation error does not prevent displaying saved results',async()=>{
 const ux=vm.createContext({state:{route:'v2-patents'},api:async()=>{throw Error('connection failed')}});
 vm.runInContext(v2,ux);
 const result=await vm.runInContext("v2AutoPrepare(false,{company_id:'a'},['patents'])",ux);
 assert.equal(result[0].status,'unverified');
 assert.match(result[0].detail.errors[0],/connection failed/);
});
test('patent preparation rechecks server cache instead of using six-hour UI cache',async()=>{
 const calls=[];const ux=vm.createContext({state:{route:'v2-patents'},api:async(path)=>{calls.push(path);return {status:'completed',detail:{}}}});
 vm.runInContext(v2,ux);
 await vm.runInContext("v2AutoPrepare(false,{company_id:'a'},['patents'])",ux);
 await vm.runInContext("v2AutoPrepare(false,{company_id:'a'},['patents'])",ux);
 assert.deepEqual(calls,['/api/v2/prepare/patents','/api/v2/prepare/patents']);
});
test('technology sections reuse standard tabs, metrics, chart cards and separate original list',()=>{
 ctx.uiDeferred=(t,b)=>t+b;
 ctx.data={company,peers:[],rules:[{name:'정제·분리'}],configured:true,start_year:2025,year:2025,as_of:'2026-12-28'};
 const overview=js("patentPanel(data,'기술 개요')");
 assert.match(overview,/확인된 특허/);assert.match(overview,/공개 확인 출원 추이/);assert.doesNotMatch(overview,/&lt;script&gt;/);
 const comparison=js("patentPanel(data,'기술 분야·비교')");assert.match(comparison,/기술 포트폴리오 비교/);
 const list=js("patentPanel(data,'특허 목록')");assert.match(list,/공개 특허 목록/);assert.match(list,/ui-record-card/);assert.match(list,/&lt;script&gt;/);
 const ux=vm.createContext({state:{route:'v2-patents'}});vm.runInContext(v2,ux);
 assert.deepEqual(Array.from(vm.runInContext("V2_TABS['v2-patents']",ux)),['기술 개요','기술 분야·비교','특허 목록']);
});
test('partial zero cannot be presented as absence and low-value signal is gone',()=>{
 assert.equal(js('patentCount({complete:false},0)'),'미확인');
 ctx.uiDeferred=(t,b)=>t+b;ctx.data={company:{...company,ipc_top:[{code:'H01L',count:300}],ipc_covered:300},peers:[],rules:[],configured:true,start_year:2021,year:2025,as_of:'2026-12-28'};
 const html=js("patentPanel(data,'기술 개요')");
 assert.match(html,/주요 기술 분야 \(IPC\)/);assert.doesNotMatch(html,/기술 변화 신호/);
});

test('IPC portfolio comparison, actual trend and joint applicants are shown only with evidence',()=>{
 ctx.uiDeferred=(t,b)=>t+b;
 const analytics={covered:20,ipc_counts:{H01L:20},ipc_profiles:[{code:'H01L',section:'전기',count:20,share:100,annual:[20],examples:[{title:'실제 발명',filed:'2025-01-01',application_number:'1020250000001'}]}],ipc_sections:[{code:'H',label:'전기',count:20}],registration_count:12,coapplication_count:2,collaborators:[{name:'공동 연구기관',count:2,latest_filed:'2025-01-01',example_number:'1020250000001'}],events:[{year:2025,published:20,registered:12}],trend:{previous_years:[2021,2022],recent_years:[2023,2024],previous_classified:20,recent_classified:20,changes:[{code:'H01L',section:'전기',previous:5,recent:20,previous_share:25,recent_share:100,share_change:75}]}};
 ctx.data={company:{...company,complete:true,analytics},peers:[{...company,id:'b',name:'비교기업',analytics:{covered:1,ipc_counts:{H01L:1}}}],rules:[],configured:true,start_year:2025,year:2025,as_of:'2026-12-28'};
 const overview=js("patentPanel(data,'기술 개요')");
 assert.match(overview,/등록 이력 확인/);assert.match(overview,/공개·등록 발생연도/);assert.match(overview,/IPC 구성비 변화/);
 const fields=js("patentPanel(data,'기술 분야·비교')");
 assert.match(fields,/IPC 기술 포트폴리오 비교/);assert.match(fields,/주요 IPC별 연간 출원 추이/);assert.match(fields,/기술 포트폴리오 변화/);
 assert.match(fields,/공동 연구기관/);assert.match(fields,/실제 발명/);
 assert.doesNotMatch(fields,/1건 · 100%/);
});
