import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../ci_studio/static/filing-ui.js',import.meta.url),'utf8');
const context=vm.createContext({state:{demo:false},num:(v,d)=>Number(v).toFixed(d),esc:v=>String(v??'').replaceAll('<','&lt;'),panel:(t,b)=>t+b,badge:v=>v,sourceBtn:id=>'source'+id,table:()=>'<table></table>'});
vm.runInContext(source.slice(source.indexOf('function deepPanel('),source.indexOf('function deepOptional(')),context);
const run=s=>vm.runInContext(s,context);
test('focus displays reconciled operating bridge, claims and missing root separately',()=>{
 const html=run(`deepPanel({scope:'CFS',year:2025,as_of:'2026-12-30',cases:{financial:{domain:'financial',title:'성과',phenomenon:[],direct_causes:[{text:'원가 감소 (회계적 기여분)',classification:'확인된 사실 및 원인',sources:[{document_id:1,locator:'row',title:'공시'}]}],root_causes:[]}}},['financial'],false,{profit_bridge:{previous:1e9,current:1.5e9,change:5e8,method:'손익계산서',effects:[{label:'매출 증가',amount:6e8},{label:'판관비 증가',amount:-1e8}]}})`);
 assert.match(html,/무엇이 변화했는가/);assert.match(html,/\+5\.00억원/);assert.match(html,/\+6\.00억원/);assert.match(html,/-1\.00억원/);
 assert.match(html,/사업적 원인은 아직 확인하지 못했습니다/);
 assert.match(html,/<details class="deep-proof deep-details">/);
});
test('unreconciled bridge is not presented as explained',()=>{
 const html=run(`deepPanel({scope:'CFS',year:2025,cases:{financial:{domain:'financial',title:'성과',phenomenon:[]}}},['financial'],false,{profit_bridge:{previous:1,current:2,change:1,effects:[{label:'invalid',amount:100}]}})`);
 assert.doesNotMatch(html,/얼마나 영향을/);assert.match(html,/검증된 비교 수치가 부족/);
});
test('margin contribution in percentage points immediately follows amount decomposition',()=>{
 const html=run(`deepPanel({scope:'CFS',year:2025,cases:{financial:{domain:'financial',title:'성과',phenomenon:[]}}},['financial'],false,{performance:{bridges:[{label:'영업이익률',change:-5,reconciles:true,effects:[{label:'매출원가율',amount:-3.5},{label:'판관비율',amount:-1.5}]}]}})`);
 assert.match(html,/영업이익률 -5\.00%p/);assert.match(html,/매출원가율 -3\.50%p/);assert.match(html,/판관비율 -1\.50%p/);
});
