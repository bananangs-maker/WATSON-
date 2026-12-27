import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ctx=vm.createContext({esc,num:x=>String(x),empty:(a,b)=>esc(a)+' '+esc(b),table:(h,r,raw)=>r.map(row=>row.map(v=>raw?v:esc(v)).join('|')).join('\n'),panel:(t,b)=>esc(t)+b,sourceBtn:id=>'source'+id,v2Card:(t,l,s)=>esc(t)+JSON.stringify(s),compareChartCard:(t,l,s)=>esc(t)+JSON.stringify(s)});
vm.runInContext(fs.readFileSync(new URL('../ci_studio/static/executive-ui.js',import.meta.url),'utf8'),ctx);
const run=s=>vm.runInContext(s,ctx);
const p={date:'2025-12-31',total:2,average_age:51,average_tenure:null,advanced_share:50,external_share:null,source_id:5,source_ids:[5],coverage:{age:2,tenure:0,degree:1,origin:0,universities:1},distributions:{universities:[{label:'<script>',count:1,percent:50},{label:'미확인',count:1,percent:50}]},people:[{name:'<img>',career:'<script>',degree:'석사',origin:'미확인'}]};
ctx.data={periods:[p],method:'공시 명단'};
test('executive panel renders coverage, raw evidence, unknown and escaped careers',()=>{
 const html=run('executiveIntelligence(data)');
 assert.match(html,/확인 1\/2명/);assert.match(html,/미확인/);assert.match(html,/source5/);assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<script>|<img>/);assert.doesNotMatch(html,/NaN|undefined/);
});
test('missing period uses honest empty state; compare uses aligned dates',()=>{
 assert.match(run('executiveIntelligence(null)'),/공시 미확인/);
 ctx.all=[{company:{name:'A'},staff:{executive_intelligence:ctx.data}},{company:{name:'B'}}];
 const html=run('executiveCompare(all)');assert.match(html,/2025-12-31/);assert.match(html,/미확인/);assert.match(html,/source5/);
});
