import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const runSource=(c,f)=>vm.runInContext(fs.readFileSync(new URL('../ci_studio/static/'+f,import.meta.url),'utf8'),c);
function harness(){
 const calls=[],pending=[];
 const c=vm.createContext({esc,num:v=>String(v),state:{serverGeneration:'one',route:'v2-people',company:'a'},api:path=>{calls.push(path);return Promise.resolve({path,count:calls.length})},table:(h,r)=>JSON.stringify([h,r]),panel:(t,b)=>t+b,empty:(t,b)=>t+b,sourceBtn:id=>'source'+id,colors:['#1557e8','#aabbcc'],URLSearchParams});
 for(const f of ['workspace-ui.js','v2.js','executive-ui.js'])runSource(c,f);
 return {c,calls,run:s=>vm.runInContext(s,c)};
}
test('bounded snapshot coalesces concurrent reads, isolates generation and invalidates',async()=>{
 const h=harness();
 await Promise.all([h.run("uiRead('/api/a')"),h.run("uiRead('/api/a')")]);assert.equal(h.calls.length,1);
 await h.run("uiRead('/api/a')");assert.equal(h.calls.length,1);
 h.run("state.serverGeneration='two'");await h.run("uiRead('/api/a')");assert.equal(h.calls.length,2);
 h.run("uiInvalidate()");await h.run("uiRead('/api/a')");assert.equal(h.calls.length,3);
 for(let i=0;i<12;i++)await h.run("uiRead('/api/'+ "+i+")");
 assert.ok(h.run('uiSnapshots.size')<=8);
});
test('a request finishing after invalidation cannot repopulate the snapshot cache',async()=>{
 const h=harness();let done;h.c.api=()=>new Promise(r=>{done=r});
 const p=h.run("uiRead('/api/a')");h.run('uiInvalidate()');done({old:true});await p;
 assert.equal(h.run('uiSnapshots.size'),0);
});
test('staff preparation is based only on the selected subject',()=>{
 const h=harness();const prep=tab=>Array.from(h.run("v2State.tabs['v2-people']="+JSON.stringify(tab)+";v2PrepareKind()"));
 assert.deepEqual(prep('인력 구성'),['staff-employees']);
 assert.deepEqual(prep('급여·생산성'),['staff-employees','staff-financial']);
 assert.deepEqual(prep('경영진 구성'),['staff-executives']);
 assert.deepEqual(prep('학력·경력'),['staff-executives']);
 assert.deepEqual(prep('임원 보수'),['staff-pay']);
});
test('employee aggregate distinguishes missing values, avoids duplicate total and preserves zero',()=>{
 const h=harness();h.c.p={rows:[{fo_bbm:'A',sexdstn:'남',sm:'10',rgllbr_co:'8',cnttk_co:'2'},{fo_bbm:'합계',sexdstn:'남',sm:'10',rgllbr_co:'8',cnttk_co:'2'},{fo_bbm:'합계',sexdstn:'여',sm:'0',rgllbr_co:'0',cnttk_co:'0'}]};
 assert.equal(h.run('peopleCounts(p).total'),10);assert.equal(h.run('peopleCounts(p).regular'),8);
 h.c.p.rows.pop();assert.equal(h.run('peopleCounts(p).total'),null);
});
test('executive cards show exactly selected date, escaping text and preserving career details',()=>{
 const h=harness();h.c.data={periods:[{date:'2024-12-31',total:1,people:[{name:'Old'}]},{date:'2025-12-31',total:1,people:[{name:'<img>',degree:'석사',career:'<script>',universities:['한빛대']}],source_ids:[123]}]};
 const html=h.run('executiveDirectory(data)');
 assert.match(html,/2024-12-31/);assert.match(html,/2025-12-31/);
 assert.doesNotMatch(html,/Old/);assert.match(html,/&lt;img&gt;/);assert.match(html,/&lt;script&gt;/);
 assert.match(html,/source123/);assert.match(h.run('executiveDirectoryPeriod(data.periods[0])'),/Old/);
});
