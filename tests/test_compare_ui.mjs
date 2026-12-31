import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function harness(){
 const calls=[],saved=new Map();
 const state={route:'compare',company:'a',companies:[{id:'a',name:'A사'},{id:'b',name:'B사'},{id:'c',name:'C사'}],demo:false};
 const context=vm.createContext({state,esc,num:v=>String(v),colors:['#1557e8','#222'],table:(h,r)=>JSON.stringify([h,r]),empty:(a,b)=>a+b,chart:()=>'<svg></svg>',panel:(a,b)=>a+b,heading:a=>a,sourceBtn:id=>'source'+id,gradeBadge:x=>x,document:{addEventListener(){}},localStorage:{getItem:k=>saved.get(k),setItem:(k,v)=>saved.set(k,v)},URLSearchParams,ctx:()=>({year:2025,quarter:3,period:'ytd',scope:'CFS',as_of:'2026-12-24',demo:false}),filingStartYear:()=>2023,api:async(path)=>{calls.push(path);return {}},toast(){},filingPeriods:{ytd:'누적'}});
 for(const file of ['v2.js','compare-ui.js'])vm.runInContext(fs.readFileSync(new URL('../ci_studio/static/'+file,import.meta.url),'utf8'),context);
 return {context,state,calls,run:src=>vm.runInContext(src,context)};
}
test('navigation removes sample mode and duplicate apply controls, and retains original evidence explorer',()=>{
 const html=fs.readFileSync(new URL('../ci_studio/static/index.html',import.meta.url),'utf8');
 const app=fs.readFileSync(new URL('../ci_studio/static/app.js',import.meta.url),'utf8');
 assert.doesNotMatch(html,/mode-toggle|mode-label|조건 적용/);
 assert.match(app,/\['notes','주석 탐색'/);assert.match(app,/\['compare','기업 비교'/);
 assert.match(app,/scheduleConditionUpdate\(\)/);
 const filing=fs.readFileSync(new URL('../ci_studio/static/filing-ui.js',import.meta.url),'utf8');
 assert.match(filing,/\['review','원문·추출 검토'\]/);
 assert.match(filing,/function filingCore/);
});
test('comparison has six distinct areas and only selected companies',()=>{
 const h=harness();
 assert.equal(h.run('COMPARE_TABS.length'),6);
 assert.deepEqual(Array.from(h.run('compareCompanies().map(c=>c.id)')),['a']);
 h.run("saveCompareSelection(['b','a','b','c'])");
 assert.deepEqual(Array.from(h.run('compareCompanies().map(c=>c.id)')),['b','a','c']);
 assert.match(h.run('compareControls(compareCompanies())'),/3\/5/);
 assert.equal(h.run("compareContext({id:'b'}).scope"),'CFS');
 assert.equal(h.run("compareContext({id:'b'}).start_year"),2023);
});
test('comparison aligns dates rather than index, and never fills missing with zero',()=>{
 const h=harness();
 h.context.all=[
  {company:{name:'A'},financial:{metrics:{revenue:{label:'매출액',unit:'원'}},rows:[{label:'2023',values:{revenue:0}},{label:'2024',values:{revenue:3e8}}]}},
  {company:{name:'B'},financial:{metrics:{revenue:{label:'매출액',unit:'원'}},rows:[{label:'2024',values:{revenue:5e8}},{label:'2025',values:{revenue:null}}]}}
 ];
 assert.deepEqual(JSON.parse(h.run("JSON.stringify(compareMetricLines(all,'revenue',compareLabels(all),false).map(v=>v.values))")),[[0,3,null],[null,5,null]]);
 assert.deepEqual(JSON.parse(h.run("JSON.stringify(compareMetricLines(all,'revenue',compareLabels(all),true).map(v=>v.values))")),[[null,3,null],[null,5,null]]);
 assert.match(h.run("compareFinancialTable(all,['revenue'],'2023')"),/0억원/);
});
test('staff count does not double count totals and refuses incomplete gender coverage',()=>{
 const h=harness();
 assert.equal(h.run("compareStaffCount({rows:[{sexdstn:'남',fo_bbm:'A',sm:'10'},{sexdstn:'남',fo_bbm:'합계',sm:'10'},{sexdstn:'여',fo_bbm:'합계',sm:'5'}]})"),15);
 assert.equal(h.run("compareStaffCount({rows:[{sexdstn:'남',fo_bbm:'합계',sm:'10'}]})"),null);
});
test('production charts require the same period, product, scope and calculation basis',()=>{
 const h=harness();
 const point=(basis,scope='CFS')=>({product:'전해액',metric:'가동률',unit:'%',basis,report_scope:scope,value:57});
 h.context.all=[{company:{id:'a',name:'A'},business:{production_series:[{year:'2025',production:[point('생산량 기준')]}]}},{company:{id:'b',name:'B'},business:{production_series:[{year:'2025',production:[point('가동시간 기준')]}]}}];
 assert.equal(h.run('compareProductionCharts(all)'),'');
 h.context.all[1].business.production_series[0].production=[point('생산량 기준')];
 assert.match(h.run('compareProductionCharts(all)'),/전해액/);
 h.context.all[1].business.production_series[0].production.push(point('생산량 기준'));
 assert.equal(h.run('compareProductionCharts(all)'),'');
});

test('annual comparison uses fiscal ending year while preserving actual dates and both series',()=>{
 const h=harness(),metrics={revenue:{label:'매출액',unit:'원'}};
 h.context.all=[
  {company:{name:'동우화인켐'},financial:{period:'annual',metrics,rows:[{year:2024,label:'2024.03',date:'2024-03-31',values:{revenue:3e8}},{year:2025,label:'2025.03',date:'2025-03-31',values:{revenue:4e8}}]}},
  {company:{name:'동진쎄미켐'},financial:{period:'annual',metrics,rows:[{year:2024,label:'2024',date:'2024-12-31',values:{revenue:5e8}},{year:2025,label:'2025',date:'2025-12-31',values:{revenue:6e8}}]}}
 ];
 assert.deepEqual(Array.from(h.run('compareLabels(all)')),['2024','2025']);
 assert.deepEqual(JSON.parse(h.run("JSON.stringify(compareMetricLines(all,'revenue',compareLabels(all),true).map(v=>v.values))")),[[3,4],[5,6]]);
 const markup=h.run("compareMetricGraph(all,'revenue')");
 assert.match(markup,/동우화인켐 · 3월 결산 2024-03-31/);
 assert.match(markup,/동진쎄미켐 · 12월 결산 2025-12-31/);
 assert.match(h.run("compareFinancialTable(all,['revenue'],'2025')"),/2025-03-31.*2025-12-31/);
 assert.match(h.run("compareMetricView(all,'summary')"),/결산월 상이/);
 h.context.all[0].financial.period=h.context.all[1].financial.period='quarter';
 assert.deepEqual(Array.from(h.run('compareLabels(all)')),['2024','2024.03','2025','2025.03']);
});
test('financial comparison skips debt, and failure in optional risk is isolated',async()=>{
 const h=harness();
 h.context.api=async path=>{h.calls.push(path);return {period:'annual',rows:[{year:2025,values:{revenue:3e8}}]}};
 h.run("v2PrepareRequest=async kind=>{if(kind==='debt')throw Error('작업을 찾지 못했습니다');return {status:'completed'}}");
 const out=await h.run("compareLoad({id:'a',name:'A'},'summary',v2Context(),false)");
 assert.equal(out.financial.rows[0].values.revenue,3e8);assert.equal(out.risk,undefined);
 assert.deepEqual(Array.from(out.errors),[]);assert.equal(h.calls.length,1);assert.match(h.calls[0],/financial/);
 h.run("compareState.summaryView='risk'");
 const risk=await h.run("compareLoad({id:'a',name:'A'},'summary',v2Context(),false)");
 assert.match(risk.errors[0],/채무상환 수집 확인 실패/);assert.equal(h.calls.length,1);
});

test('company comparison refuses to combine results across server generations',async()=>{
 const h=harness();h.state.serverGeneration='initial';
 h.run("saveCompareSelection(['a','b']);compareLoad=async company=>{if(company.id==='b')state.serverGeneration='replacement';return {company,errors:[]}}");
 await assert.rejects(h.run('comparePage()'),e=>e.code==='server_changed');
 assert.equal(h.run('compareState.data'),null);
});
test('fatal authentication error cannot become an ordinary missing source',async()=>{
 const h=harness();
 h.run("v2PrepareRequest=async()=>{const e=Error('로그인 필요');e.status=401;throw e}");
 await assert.rejects(h.run("compareLoad({id:'a',name:'A'},'summary',v2Context(),false)"),e=>e.status===401);
 assert.equal(h.calls.length,0);
});
