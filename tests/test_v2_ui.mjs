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
