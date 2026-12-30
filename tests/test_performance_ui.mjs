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

test('generated analysis removes redundant caution from cached text but keeps evidence and genuine data gaps',()=>{
 const c=context();
 const reason='매출원가율이 상승했습니다. 판매량·판가·제품 믹스·원재료 사용량·연결범위 중 발생 원인은 별도 검증해야 합니다.';
 assert.equal(c.compactAnalysisText(reason),'매출원가율이 상승했습니다.');
 assert.equal(c.compactAnalysisText('매출원가 증가율이 매출 증가율을 상회하여 매출원가율이 상승했습니다. 원가 성장률 둔화만으로 원가 구조 개선을 판단하지 않습니다.'),'매출원가 증가율이 매출 증가율을 상회하여 매출원가율이 상승했습니다.');
 assert.equal(c.compactAnalysisText('공시 설명: '+reason),'공시 설명: '+reason);
 assert.equal(c.compactAnalysisText('손익 반영 감가·무형상각비 비교 미확인.'),'손익 반영 감가·무형상각비 비교 미확인.');
 const html=c.performancePanel({performance:{annual:false,bridges:[{label:'영업이익',unit:'원',change:1,previous:2,current:3,residual:0,reconciles:true,method:'공시 손익',effects:[{label:'매출 증가',amount:1,contribution:100,evidence_ids:[]}],evidence_ids:[]}],hypotheses:[{title:'제조·판매 단계 원가 부담',status:'부분 확인',reason,next_step:'관련 주석 및 원문 확인',evidence_ids:['E1']}],gaps:['손익 반영 감가·무형상각비 비교 미확인.']},evidence:{E1:{label:'매출원가율',year:2025,value:3,document_id:1,locator:'공시 표'}}},['financial']);
 assert.match(html,/매출 증가/);assert.match(html,/손익 반영 감가·무형상각비 비교 미확인/);
 assert.doesNotMatch(html,/가설 검증 및 반증|제조·판매 단계 원가 부담|부분 확인|별도 검증해야|다음 검증|관련 주석 및 원문 확인/);
});

test('unverified-only hypotheses do not create a performance result panel',()=>{const c=context();assert.equal(c.performancePanel({performance:{annual:false,bridges:[],hypotheses:[{title:'검토 필요',status:'근거 부족',reason:'추가 검증 필요'}],gaps:['자료 없음']}},['financial']),'');});

test('variance waterfall, factor drill-down and period history render only supported results',()=>{
 const c=context();
 const b={label:'매출원가',unit:'원',domain:'financial',previous:100,current:130,change:30,residual:0,method:'Shapley',effects:[{label:'규모 효과',amount:40,contribution:133.3,input:{previous:100,current:140,change:40,unit:'원'},children:[{label:'하위 효과',amount:40,evidence_ids:[]}],evidence_ids:[]},{label:'비용률 효과',amount:-10,contribution:-33.3,evidence_ids:[]}],evidence_ids:[]};
 const html=c.performancePanel({performance:{bridges:[b],variance_history:[{...b,year:2024},{...b,year:2025}]},evidence:{}},['financial']);
 assert.match(html,/워터폴/);assert.match(html,/최대 기여 요인/);assert.match(html,/하위 효과/);assert.match(html,/기간별 기여도 변화/);
 assert.equal(c.performancePanel({performance:{bridges:[b]},evidence:{}},['production']),'');
});
