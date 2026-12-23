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
 assert.deepEqual(Array.from(js('V2_ROUTES')),['v2-summary','v2-business','v2-finance','v2-fundamental','v2-valuation']);
 assert.equal(js('V2_TABS["v2-business"].length'),8);
 const app=fs.readFileSync(new URL('../ci_studio/static/app.js',import.meta.url),'utf8');
 const html=fs.readFileSync(new URL('../ci_studio/static/index.html',import.meta.url),'utf8');
 assert.doesNotMatch(app.match(/const menus=.*?;/s)[0],/v2-shareholder|v2-stock|v2-integrations/);
 assert.doesNotMatch(app,/dataStatusCard\(\)|OpenDART 키 적용/);
 assert.doesNotMatch(html,/공시 원문과 수치를 확인하는|모든 판단에는 출처와 기준일/);
});
test('prepare target follows menu, not provider configuration',()=>{
 js("state.route='v2-business';v2State.tabs['v2-business']='사업부문'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['business']);
 js("v2State.tabs['v2-business']='업황'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['industry']);
 js("state.route='v2-valuation'");
 assert.deepEqual(Array.from(js('v2PrepareKind()')),['market']);
});

test('report preserves spans, tables, and escapes external content',()=>{
 const markup=js("v2ReportBlocks([{type:'paragraph',text:'<script>'},{type:'table',rows:[[{text:'품목',header:true,rowSpan:2,colSpan:1}],[{text:'전해액'}]]}])");
 assert.match(markup,/&lt;script&gt;/);assert.match(markup,/<th rowspan="2" colspan="1">품목/);assert.match(markup,/전해액/);assert.doesNotMatch(markup,/<script>/)
});
