import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import fs from 'node:fs';
function context(){
 const c=vm.createContext({document:{addEventListener(){}},esc:s=>String(s).replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x])),num:(n)=>n==null?'—':Number(n).toFixed(2),table:(h,r)=>JSON.stringify([h,r]),panel:(title,content)=>title+content,badge:s=>s,chart:()=>'',sourceBtn:()=>''});
 vm.runInContext(fs.readFileSync(new URL('../ci_studio/static/filing-ui.js',import.meta.url),'utf8'),c);return c;
}
test('performance assumptions require explicit inputs and distinguish CAPEX from cash flows',()=>{
 const c=context();
 const r=c.performanceAssumptionResult('scenario',{price:10,volume:5,cost:7,ocf:-3,capex:4},{sales:100,op:20,ocf:25,capex:10});
 assert.ok(Math.abs(r.revenue-115.5)<1e-9);
 assert.ok(Math.abs(r.profit-28.5)<1e-9);
 assert.equal(r.fcf,8);
 assert.equal(c.performanceAssumptionResult('scenario',{price:NaN,volume:5,cost:7,ocf:-3,capex:4},{sales:100,op:20,ocf:25,capex:10}),null);
 const w=c.performanceAssumptionResult('wacc',{rf:3,beta:1,premium:5,debtRate:4,tax:25,equity:300,debt:200},{nopat:100,capital:500});
 assert.ok(Math.abs(w.wacc-6)<1e-9);assert.equal(w.eva,70);
});
test('performance panel escapes labels and distinguishes missing data and negative contribution',()=>{
 const c=context();
 assert.equal(c.performancePanel({}), '');
 const p={annual:false,bridges:[{label:'<script>',unit:'%p',change:-1,previous:2,current:1,residual:0,reconciles:true,method:'identity',effects:[{label:'cost',amount:-3,contribution:300,evidence_ids:[]},{label:'offset',amount:2,contribution:-200,evidence_ids:[]}],evidence_ids:[]}],gaps:['<missing>']};
 const html=c.performancePanel({performance:p,evidence:{}},['financial']);
 assert.ok(html.includes('&lt;script&gt;'));assert.ok(html.includes('&lt;missing&gt;'));assert.ok(html.includes('300.00%'));assert.ok(html.includes('-200.00%'));
});
