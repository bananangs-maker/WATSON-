import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../ci_studio/static/filing-ui.js',import.meta.url),'utf8');
const context=vm.createContext({state:{demo:false},num:(v,d)=>Number(v).toFixed(d),esc:v=>String(v??'').replaceAll('<','&lt;'),panel:(t,b)=>t+b,badge:v=>v,sourceBtn:id=>'source'+id,table:()=>'<table></table>'});
vm.runInContext(source.slice(source.indexOf('function compactAnalysisText('),source.indexOf('function filingFindings(')),context);
vm.runInContext(source.slice(source.indexOf('function deepPanel('),source.indexOf('function deepOptional(')),context);
const run=s=>vm.runInContext(s,context);
test('focus displays reconciled operating bridge, claims and missing root separately',()=>{
 const html=run(`deepPanel({scope:'CFS',year:2025,as_of:'2026-12-30',cases:{financial:{domain:'financial',title:'성과',phenomenon:[],direct_causes:[{text:'원가 감소 (회계적 기여분)',classification:'확인된 사실 및 원인',sources:[{document_id:1,locator:'row',title:'공시'}]}],root_causes:[]}}},['financial'],false,{profit_bridge:{previous:1e9,current:1.5e9,change:5e8,method:'손익계산서',effects:[{label:'매출 증가',amount:6e8},{label:'판관비 증가',amount:-1e8}]}})`);
 assert.match(html,/핵심 변화/);assert.match(html,/\+5\.00억원/);assert.match(html,/\+6\.00억원/);assert.match(html,/-1\.00억원/);
 assert.doesNotMatch(html,/사업적 원인은 아직 확인하지 못했습니다|원인 및 근거|다음 확인 사항/);
 assert.match(html,/<details class="deep-proof deep-details">/);
});
test('unreconciled bridge is not presented as explained',()=>{
 const html=run(`deepPanel({scope:'CFS',year:2025,cases:{financial:{domain:'financial',title:'성과',phenomenon:[]}}},['financial'],false,{profit_bridge:{previous:1,current:2,change:1,effects:[{label:'invalid',amount:100}]}})`);
 assert.equal(html,'');
});
test('margin contribution in percentage points immediately follows amount decomposition',()=>{
 const html=run(`deepPanel({scope:'CFS',year:2025,cases:{financial:{domain:'financial',title:'성과',phenomenon:[]}}},['financial'],false,{performance:{bridges:[{label:'영업이익률',change:-5,reconciles:true,effects:[{label:'매출원가율',amount:-3.5},{label:'판관비율',amount:-1.5}]}]}})`);
 assert.match(html,/영업이익률 -5\.00%p/);assert.match(html,/매출원가율 -3\.50%p/);assert.match(html,/판관비율 -1\.50%p/);
});

test('only sourced results appear; no placeholder cards, unverified hypotheses or generic followups',()=>{
 const html=run(`deepPanel({scope:'CFS',year:2025,cases:{
  financial:{domain:'financial',title:'성과',phenomenon:[{text:'영업익 증가',classification:'확인된 사실 및 원인',sources:[{document_id:1,locator:'row',title:'공시'}]}],direct_causes:[{text:'공시 설명: 판가 상승',classification:'확인된 사실 및 원인',sources:[{document_id:1,locator:'row',title:'공시'}]},{text:'근거 미확인',classification:'미확인 사항',sources:[]}],gaps:[{text:'추가 원문을 확인하십시오.',classification:'미확인 사항',sources:[]}]},
  production:{domain:'production',title:'설비',phenomenon:[{text:'자료 없음',classification:'미확인 사항',sources:[]}]}
 }},['financial','production'],false,{performance:{hypotheses:[{title:'확인 필요 가설',status:'근거 부족',reason:'원인 확인 필요',evidence_ids:[]},{title:'부분 확인 가설',status:'부분 확인',reason:'일부 확인',evidence_ids:['E1']}]}})`);
 assert.match(html,/핵심 변화/);assert.match(html,/공시 설명: 판가 상승/);assert.match(html,/원인 및 근거/);assert.match(html,/source1/);
 assert.doesNotMatch(html,/원인 확인 필요|근거 미확인|추가 원문을 확인하십시오|자료 없음|확인 필요 가설|부분 확인 가설|교차 검증 결과|<h3>설비<\/h3>/);
});
test('no result still allows silent automatic source discovery',()=>{
 const html=run(`deepPanel({version:2,scope:'CFS',year:2025,quarter:4,discovery_needed:true,cases:{financial:{domain:'financial',title:'성과',phenomenon:[]}}},['financial'],true,{})`);
 assert.match(html,/data-deep-auto="financial"/);assert.match(html,/ hidden>/);assert.doesNotMatch(html,/심층 원인 분석|검증 수치가 부족/);
});
