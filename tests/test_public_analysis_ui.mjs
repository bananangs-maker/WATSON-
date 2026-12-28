import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../ci_studio/static/public-analysis-ui.js',import.meta.url),'utf8');
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ctx=vm.createContext({esc,num:v=>v==null?'미확인':String(v),uiMetrics:xs=>xs.flat().map(esc).join(' '),panel:(t,b,a='')=>esc(t)+b+a,
 table:(h,r)=>[h,...r].flat().map(esc).join(' '),empty:(t,b)=>esc(t)+' '+esc(b),uiDeferred:(t,b)=>esc(t)+b,
 v2Card:(title,labels,series)=>esc(title)+' '+labels.join(' ')+' '+JSON.stringify(series)});
vm.runInContext(source,ctx);
const js=s=>vm.runInContext(s,ctx);
test('separate-scope finance fallback preserves identity and null amounts',()=>{
 ctx.data={series:[{scope:'OFS',currency:'KRW',status:'candidate',points:[{year:2025,values:{revenue:0,operating_profit:null,assets:500}}]}]};
 const html=js("publicFinanceCharts(data,true,'CFS')");
 assert.match(html,/별도/);assert.match(html,/법인 일치 확인 필요/);assert.match(html,/기관 매출액 0/);assert.match(html,/기관 영업이익 미확인/);
});
test('employment preserves per-workplace values, monthly holes and separate insurance',()=>{
 ctx.data={workplaces:[{name:'A<script>',address:'서울',latest:{members:12,month:'2025-11',acquired:2,lost:1},mom:null,yoy:2,history:[{month:'2025-10',members:null},{month:'2025-11',members:12,acquired:2,lost:1}]}],insurance:{status:'matched',rows:[{'사업장명':'보험 사업장','상시인원':'9'}]}};
 const chart=js('publicEmploymentAnalysis(data,false)');
 assert.match(chart,/A&lt;script&gt;/);assert.doesNotMatch(chart,/<script>/);assert.match(chart,/\[null,12\]/);
 const compact=js('publicEmploymentAnalysis(data,true)');assert.match(compact,/고용보험/);assert.match(compact,/보험 사업장 9/);assert.doesNotMatch(compact,/21명/);
});
test('factory candidate count does not equate to actual production capacity; manual hint escaped',()=>{
 ctx.data={analysis:{plants:[{id:'1',addresses:['여수'],products:['용제'],parks:[],industries:[],registered:[],workers:[]}],regions:{전남:1},parks:[],products:['용제'],unidentified_rows:2,hint:{park:'"><script>'}}};
 const html=js("publicAnalysisPanel('factories',data)");
 assert.match(html,/등록공장 후보 1곳/);assert.match(html,/공장관리번호 미확인 2행/);assert.doesNotMatch(html,/<script>/);assert.match(html,/&lt;script&gt;/);
});
test('factory dashboard uses chart grid and searchable records, preserves candidate caveat',()=>{
 ctx.uiSearchList=(id,ph,items,render)=>items.map(render).join('');
 ctx.data={plants:[{id:'1',addresses:['여수'],products:['용제'],parks:['여수산단'],industries:[],registered:[],workers:[]},{id:'2',addresses:['순천'],products:['용제'],parks:['순천산단'],industries:[],registered:[],workers:[]}],regions:{전남:2},parks:['여수산단','순천산단'],products:['용제']};
 const html=js('publicFactoryAnalysis(data,false)');
 assert.match(html,/등록공장 후보 2곳/);assert.match(html,/v2-grid/);assert.match(html,/산업단지별 등록 후보/);assert.match(html,/주생산품별 등록 후보/);
 assert.match(html,/ui-record-card/);assert.match(html,/생산시설 전체 수치 표/);assert.match(html,/전체 공장 수가 아닙니다/);
});
