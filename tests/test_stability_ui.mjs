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
