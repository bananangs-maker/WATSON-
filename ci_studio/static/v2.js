const scopeFallbackCompanies=new Set();
'use strict';
// V2 dashboard: explicit units, null gaps, period-aligned financial and market series.
const V2_ROUTES=['v2-summary','v2-business','v2-people','v2-patents','v2-disclosures','v2-finance','v2-fundamental','v2-valuation','v2-debt'];
const V2_NAMES={'v2-summary':'기업 요약','v2-business':'사업정보','v2-people':'인력·경영진','v2-patents':'기술 동향','v2-disclosures':'공시 자료','v2-finance':'재무정보','v2-fundamental':'펀더멘탈','v2-valuation':'밸류에이션','v2-debt':'채무상환'};
const V2_TABS={'v2-business':['사업부문','사업지역','업황','가동률','연구개발비','자회사·출자','지분구조','생산시설'],
 'v2-patents':['기술 개요','기술 분야·비교','특허 목록'], 'v2-people':['인력 구성','급여·생산성','경영진 구성','학력·경력','임원 보수','임원 명단'], 'v2-disclosures':['사업의 내용','매출 상세','수주·투자','생산·연구개발','정정 이력','임직원 원문'], 'v2-debt':['상환 개요','만기 일정','계약·풋옵션','현금흐름 시나리오','위험·검증'],
 'v2-finance':['손익계산서','재무상태표','현금흐름표','공시 원문'],'v2-fundamental':['수익성','성장성','안정성','효율성','유동성 갭']};
const v2State={tabs:{},mode:'chart',hidden:new Set(),edit:false,feed:false,forecast:false,industryResults:[],industryData:[],category:'',reportSection:'',reportContext:null,jobs:{},prepared:new Map(),researchPeers:new Map()};
const V2_GROUPS={
 'v2-summary':[['실적',['revenue','gross_profit','operating_profit','net_income'],'bar'],['재무현황',['equity','liabilities','debt_ratio'],'bar'],['현금흐름',['fcf','cfo','cfi','cff'],'bar'],['이익률',['gross_margin','operating_margin','net_margin','revenue']],['매출 성장률',['revenue_growth','gross_profit_growth']],['ROE 듀퐁 분석',['roe','dupont_margin','asset_turnover','leverage']]],
 '손익계산서':[['실적',['revenue','operating_profit','net_income'],'bar'],['매출액',['revenue'],'bar'],['영업이익',['operating_profit'],'bar'],['매출액 구성',['revenue','cogs','gross_profit'],'bar'],['매출액 성장률',['revenue_growth','price_return']],['매출총이익',['gross_profit'],'bar'],['영업이익 성장률',['operating_profit_growth']],['매출총이익 성장률',['gross_profit_growth']],['순이익',['net_income'],'bar'],['순이익 성장률',['net_income_growth']],['비용 구조',['cogs','sga','rd_expense'],'bar'],['비용 증가율',['cogs_growth','sga_growth','revenue_growth']],['비용률',['cogs_ratio','sga_ratio','cost_ratio','revenue']],['이익률',['gross_margin','operating_margin','net_margin','ebitda_margin']],['금융손익',['finance_income','finance_cost'],'bar'],['기타손익',['other_income','other_cost'],'bar'],['세전이익과 법인세',['pretax_profit','tax'],'bar'],['EBITDA와 감가상각',['ebitda','operating_profit','pnl_da'],'bar']],
 '재무상태표':[['자산 구성',['current_assets','noncurrent_assets'],'bar'],['자본과 시가총액',['equity','market_cap']],['재무현황',['equity','liabilities','debt_ratio'],'bar'],['자산과 부채',['assets','liabilities'],'bar'],['유형자산',['ppe','assets'],'bar'],['무형자산',['intangible','goodwill'],'bar'],['자료상 투자자산',['financial_assets','ppe','intangible'],'bar'],['금융자산·부채',['financial_assets','financial_liabilities'],'bar'],['순금융자산',['net_financial_assets'],'bar'],['순금융자산과 시가총액',['net_financial_assets','market_cap']],['운전자본',['current_assets','current_liabilities','working_capital'],'bar'],['순영업운전자본',['receivables','inventory','payables','operating_wc'],'bar'],['회전율',['ar_turnover','inventory_turnover','ap_turnover']],['자본 구성',['capital','capital_surplus','retained','minority_equity'],'bar'],['이익잉여금',['retained','net_income'],'bar'],['지배주주 자본',['parent_equity','equity']],['부채 현황',['short_debt','current_long_debt','long_debt','bonds','leases'],'bar']],
 '현금흐름표':[['현금흐름',['fcf','cfo','cfi','cff'],'bar'],['현금흐름 vs 실적',['cfo','operating_profit','net_income']],['현금전환비율 (CCR)',['cfo','net_income','ccr_signed']],['CAPEX vs 현금흐름',['cfo','capex','fcf'],'bar'],['CAPEX vs 실적',['capex','operating_profit','revenue'],'bar'],['매출액 대비 CAPEX 비율',['capex_ratio']],['CAPEX 상세',['capex_ppe','capex_intangible','capex_advance'],'bar']],
 '수익성':[['ROE 듀퐁분석',['roe','dupont_margin','asset_turnover','leverage']],['ROE–PBR',['roe','pbr'],'scatter'],['자본 효율성',['roa','roe','roic','gp_assets']],['지배주주 ROE',['parent_roe','roe']],['이익률',['gross_margin','operating_margin','net_margin','revenue']],['비용률',['cogs_ratio','sga_ratio','cost_ratio','revenue']]],
 '성장성':[['매출액 성장률 (YoY)',['revenue_growth','gross_profit_growth','price_return']],['이익 성장률 (YoY)',['revenue_growth','gross_profit_growth','operating_profit_growth','net_income_growth']],['EPS Growth – PER',['eps_growth','per'],'scatter'],['비용 증가율 (YoY)',['revenue_growth','cogs_growth','sga_growth']],['자본 성장률 (YoY)',['assets_growth','liabilities_growth','equity_growth','parent_equity_growth']]],
 '안정성':[['부채비율',['equity','liabilities','debt_ratio'],'bar'],['유동비율',['current_assets','current_liabilities','current_ratio'],'bar'],['이자보상배율',['interest_coverage']],['당좌비율',['quick_ratio']],['순차입금 / EBITDA',['net_debt_ebitda']]],
 '효율성':[['회전율',['ar_turnover','inventory_turnover','ap_turnover']],['영업 순환주기',['operating_cycle','dso','dio'],'bar'],['현금 회전일수',['ccc','dpo','operating_cycle'],'bar'],['현금전환비율 (CCR)',['cfo','net_income','ccr_signed']],['매출채권·재고·매입채무 회전일수',['dso','dio','dpo']]],
 'v2-valuation':[['시가총액',['market_cap'],'bar'],['종가',['close']],['PER / PBR',['per','pbr']],['PSR / PCR',['psr','pcr']],['EV / EBITDA',['ev_ebitda']],['ROE–PBR',['roe','pbr'],'scatter'],['EPS Growth–PER',['eps_growth','per'],'scatter'],['기업가치와 시가총액',['ev','market_cap'],'bar']],
 'v2-stock':[['종가 추이 (미수정)',['close']],['시가총액',['market_cap'],'bar'],['거래량',['volume'],'bar'],['거래대금',['turnover'],'bar'],['상장주식수',['shares']],['전년동기 종가 변동률',['price_return']]]
};
// Select accounting presentation from verified statement shape, never issuer name.
const FINANCIAL_INSTITUTION_GROUPS={
 'v2-summary':[['금융 영업 실적',['net_interest_income','net_fee_income','insurance_service_result','operating_profit','net_income'],'bar'],['자산·부채·자본',['assets','liabilities','equity'],'bar'],['수익성',['roe','roa']],['영업이익 및 충당금',['pre_provision_profit','credit_loss_charge','operating_profit'],'bar']],
 '손익계산서':[['금융 영업 실적',['net_interest_income','net_fee_income','insurance_service_result'],'bar'],['영업이익·충당금',['pre_provision_profit','credit_loss_charge','operating_profit'],'bar'],['순이익',['net_income','parent_income'],'bar'],['손익 성장률',['operating_profit_growth','net_income_growth']]],
 '재무상태표':[['자산·부채·자본',['assets','liabilities','equity'],'bar'],['자본 구성',['parent_equity','minority_equity'],'bar']],
 '현금흐름표':[['공시 현금흐름',['cfo','cfi','cff'],'bar']],
 '수익성':[['자본 수익성',['roe','parent_roe','roa']],['금융 영업 실적',['net_interest_income','net_fee_income','operating_profit'],'bar']],
 '성장성':[['손익 성장률',['operating_profit_growth','net_income_growth']],['자산·자본 성장률',['assets_growth','equity_growth']]],
 '안정성':[['공시 자산·부채·자본',['assets','liabilities','equity'],'bar']],
 '효율성':[['자산·자본 수익성',['roe','roa']]],
 'v2-valuation':[['시가총액',['market_cap'],'bar'],['종가',['close']],['PER / PBR',['per','pbr']],['ROE–PBR',['roe','pbr'],'scatter']]
};
function v2FinancialGroups(data,key){return (data.statement_profile==='financial_institution'?FINANCIAL_INSTITUTION_GROUPS[key]:null)||V2_GROUPS[key]||[]}
function v2ProfileNotice(data){return data.statement_profile==='financial_institution'?'<p class="small muted">금융업 공시 구조 · 순이자·순수수료·보험손익 중심. 제조업 회전율 및 일반기업 위험 산식은 적용하지 않으며 규제 건전성 지표는 별도 검증 대상입니다.</p>':''}
function v2Amount(v,unit){return v==null?'미확인':unit==='원'?num(v/1e8,2)+' 억원':num(v,2)+(unit?' '+unit:'')}
function v2Display(v,unit){return v==null?null:unit==='원'?v/1e8:v}
function v2Units(unit){return unit==='원'?'억원':unit}
function v2Context(){const c=ctx(),base={company_id:state.company,as_of:c.as_of,year:c.year,quarter:c.quarter,period:c.period,scope:c.scope,demo:c.demo,start_year:filingStartYear(c.year)};
 if(state.route==='v2-disclosures'&&(v2State.tabs[state.route]||'사업의 내용')==='사업의 내용'&&v2State.reportContext?.key===JSON.stringify(base)){
  const r=v2State.reportContext;return {...base,year:r.year,quarter:r.quarter,period:r.quarter===4?'annual':'quarter',start_year:Math.min(r.year,base.start_year)};
 }return base}
function v2ReportBase(){const c=ctx();return {company_id:state.company,as_of:c.as_of,year:c.year,quarter:c.quarter,period:c.period,scope:c.scope,demo:c.demo,start_year:filingStartYear(c.year)}}
function v2Query(){const {company_id,...query}=v2Context();return qs(query)}
function v2Subtabs(route){let tabs=V2_TABS[route]||[],active=tabs.includes(v2State.tabs[route])?v2State.tabs[route]:tabs[0];return tabs.length?'<div class="v2-tabs" role="group" aria-label="분석 분야">'+tabs.map(t=>'<button data-v2="tab" data-value="'+esc(t)+'" aria-pressed="'+(active===t)+'" class="'+((v2State.tabs[route]||tabs[0])===t?'selected':'')+'">'+esc(t)+'</button>').join('')+'</div>':''}
function v2Tools(){return '<div class="v2-controls"><button data-v2="mode" class="'+(v2State.mode==='chart'?'selected':'')+'">차트</button><button data-v2="mode" class="'+(v2State.mode==='table'?'selected':'')+'">표</button><button data-v2="edit">'+(v2State.edit?'편집 완료':'화면 편집')+'</button><button data-v2="reset">기본 배열</button><button data-v2="feed">'+(v2State.feed?'공시 피드 닫기':'공시 피드')+'</button></div>'}
// Reserve room for the formatted tick labels before laying out the SVG.
// The chart uses 12px text; conservative glyph widths avoid clipping without
// DOM measurements, extra renders, or any change to the underlying values.
function chartTickLabels(min,max,digits=1){
 return Array.from({length:5},(_,i)=>{const value=min+(max-min)*i/4;return {value,label:num(value,digits)}});
}
function chartLabelWidth(label){return [...String(label)].reduce((width,c)=>width+(/[,.]/.test(c)?6:10),0)}
function chartAxisMargin(ticks,minimum){return Math.max(minimum,...ticks.map(t=>chartLabelWidth(t.label)+18))}
// Keep category labels within their own horizontal slots. Conservative widths
// cover Korean and Latin text at the 12px chart font, with no DOM measuring.
function chartCategoryWidth(text){return [...String(text)].reduce((sum,c)=>sum+(/\s/.test(c)?5:/[\x21-\x7e]/.test(c)?10:14),0)}
function chartShortLabel(text,budget){
 const full=String(text??'');if(chartCategoryWidth(full)<=budget)return full;
 const suffix='…',suffixWidth=chartCategoryWidth(suffix);if(budget<suffixWidth)return '';
 let result='',used=0;for(const c of full){const width=chartCategoryWidth(c);if(used+width+suffixWidth>budget)break;result+=c;used+=width}
 return result.trimEnd()+suffix;
}
function chartCategoryLabels(labels,x,width,y){
 if(!labels.length)return '';
 const n=labels.length,span=x(n-1)-x(0);
 const count=Math.min(n,9,Math.max(2,Math.floor(span/64)+1));
 const indices=Array.from({length:count},(_,i)=>count===1?0:Math.round(i*(n-1)/(count-1)));
 return indices.map((i,k)=>{
  const at=x(i),left=k?(x(indices[k-1])+at)/2:3,right=k<count-1?(x(indices[k+1])+at)/2:width-3;
  const budget=2*Math.max(0,Math.min(at-left,right-at)-6),full=String(labels[i]??''),label=chartShortLabel(full,budget);
  return label?'<text class="axis-category" x="'+at+'" y="'+y+'" text-anchor="middle"><title>'+esc(full)+'</title>'+esc(label)+'</text>':'';
 }).join('');
}
// Shared by both chart renderers. Connect observed values of each individual
// series; a missing period or unverified comparison uses a dotted connector.
// The connectors never create a data point, change a value or merge series.
function chartObservationPaths(values,x,y,breaks){
 let confirmed='',caution='',previous=null;
 values.forEach((value,i)=>{
  if(!Number.isFinite(value))return;
  const position=x(i)+' '+y(value);
  const separated=previous&&(i!==previous.index+1||breaks?.[i]);
  confirmed+=(previous&&!separated?'L':'M')+position+' ';
  if(separated)caution+='M'+previous.position+' L'+position+' ';
  previous={index:i,position};
 });
 return {confirmed,caution};
}
function chartObservationStrokes(paths,color,width=2){
 return (paths.confirmed?'<path class="series-confirmed" d="'+paths.confirmed+'" fill="none" stroke="'+color+'" stroke-width="'+width+'" stroke-linecap="round" stroke-linejoin="round" pointer-events="none"/>':'')+
 (paths.caution?'<path class="series-caution" d="'+paths.caution+'" fill="none" stroke="'+color+'" stroke-width="'+width+'" stroke-opacity=".85" stroke-dasharray="2 5" stroke-linecap="round" pointer-events="none"/>':'');
}
function chartCautionLegend(visible){
 return visible?'<span class="muted" title="동일 항목의 확인된 관측값을 연결한 선이며, 중간 기간 값 또는 비교 기준은 확인되지 않았습니다.">점선: 결측·비교 주의</span>':'';
}
// The original labels, values and reconciliation status are never changed.
// A unique superficial label change is a visual candidate, not a verified
// business reclassification. Do not equate an "other" bucket with its parent.
function chartBusinessNameKey(name){
 let key=String(name??'').normalize('NFKC').trim().toLowerCase().replace(/\s+/g,'');
 const other=/(?:기타|등|외)$/.test(key);
 if(other)key=key.replace(/(?:기타|등|외)$/,'');
 key=key.replace(/(?:사업부문|사업부|부문|사업|소재)$/,'');
 return key.length>=2?key+(other?'|other':'|main'):'';
}
function chartBusinessNameLinks(years){
 const links=new Map();
 const index=rows=>{
  const grouped=new Map();
  for(const {name} of rows){
   const key=chartBusinessNameKey(name);
   if(key)grouped.set(key,[...(grouped.get(key)||[]),name]);
  }
  return grouped;
 };
 for(let i=1;i<years.length;i++){
  const before=years[i-1],after=years[i];
  // Compare adjacent annual snapshots only, with the same disclosed basis.
  if(Number(after.year)-Number(before.year)!==1||before.basis!==after.basis)continue;
  const a=index(before.rows),b=index(after.rows);
  const priorNames=new Set(before.rows.map(r=>r.name)),nextNames=new Set(after.rows.map(r=>r.name));
  for(const [key,oldNames] of a){
   const newNames=b.get(key);
   if(oldNames.length!==1||newNames?.length!==1)continue;
   const [fromName]=oldNames,[toName]=newNames;
   if(fromName===toName||nextNames.has(fromName)||priorNames.has(toName))continue;
   links.set(toName,[...(links.get(toName)||[]),{fromName,fromIndex:i-1,toIndex:i}]);
  }
 }
 return links;
}
function chartReferenceStrokes(series,x,y,isLine=()=>true){
 const paths=[];
 for(const target of series){
  if(!isLine(target))continue;
  for(const link of target.referenceLinks||[]){
   const sources=series.filter(s=>s.name===link.fromName&&s.unit===target.unit&&isLine(s));
   if(sources.length!==1||sources[0]===target||link.toIndex!==link.fromIndex+1)continue;
   const a=sources[0].values[link.fromIndex],b=target.values[link.toIndex];
   if(!Number.isFinite(a)||!Number.isFinite(b))continue;
   paths.push('<path class="series-name-reference" d="M'+x(link.fromIndex)+' '+y(a,sources[0])+' L'+x(link.toIndex)+' '+y(b,target)+'" fill="none" stroke="currentColor" stroke-width="2.4" stroke-opacity=".65" stroke-dasharray="2 5" stroke-linecap="round" aria-label="'+esc(link.fromName+' → '+target.name+' · 명칭 유사, 동일 분류 미확인')+'" pointer-events="none"/>');
  }
 }
 return paths;
}
function chartReferenceLegend(visible){
 return visible?'<span class="muted" title="원문 명칭이 유사한 분류 사이의 참고 연결입니다. 사업 범위의 동일 여부는 확인되지 않았으며 증감 비교에 사용할 수 없습니다.">점선: 명칭 유사·동일 분류 미확인</span>':'';
}
function v2Chart(labels,series,title,kind='line'){
 // Scale each explicit unit independently; connect observations without filling missing periods.
 const units=[...new Set(series.map(s=>s.unit))];
 if(!series.some(s=>s.values.some(v=>v!=null&&Number.isFinite(v))))return empty('수치 미확인','');
 if(kind==='scatter'){
  const [a,b]=series;const points=labels.map((l,i)=>({l,x:a.values[i],y:b.values[i]})).filter(p=>Number.isFinite(p.x)&&Number.isFinite(p.y));
  if(!points.length)return empty('수치 미확인','');
  let minX=Math.min(...points.map(p=>p.x)),maxX=Math.max(...points.map(p=>p.x)),minY=Math.min(...points.map(p=>p.y)),maxY=Math.max(...points.map(p=>p.y));
  if(minX===maxX){const pad=Math.max(0.1,Math.abs(minX)*.05);minX-=pad;maxX+=pad}
  if(minY===maxY){const pad=Math.max(0.1,Math.abs(minY)*.05);minY-=pad;maxY+=pad}
  const xTicks=chartTickLabels(minX,maxX),yTicks=chartTickLabels(minY,maxY);
  const L=Math.max(chartAxisMargin(yTicks,75),Math.ceil(chartLabelWidth(xTicks[0].label)/2+12));
  const R=Math.max(35,Math.ceil(chartLabelWidth(xTicks.at(-1).label)/2+12));
  const w=Math.max(700,L+R+280,L+R+4*(Math.max(...xTicks.map(t=>chartLabelWidth(t.label)))+12));
  const x=v=>L+(v-minX)/(maxX-minX)*(w-L-R),y=v=>255-(v-minY)/(maxY-minY)*225;
  // XY scatter charts share one chronological trajectory through actual observations.
  // The connecting path is not a regression line or estimated intermediate data.
  const trajectory=points.length>1?'<path class="scatter-trajectory" d="'+points.map((p,i)=>(i?'L':'M')+x(p.x)+' '+y(p.y)).join(' ')+'" fill="none" stroke="#1557e8" stroke-width="2" stroke-opacity=".85" stroke-dasharray="2 5" stroke-linecap="round" stroke-linejoin="round" pointer-events="none"/>':'';
  return '<svg class="chart" viewBox="0 0 '+w+' 310" role="img" aria-label="'+esc(title+(trajectory?' · 확인된 기간순 연결':''))+'"><path d="M'+L+' 30V255H'+(w-R)+'" stroke="currentColor" fill="none" stroke-opacity=".4"/>'+xTicks.map((t,i)=>'<text class="axis-tick" data-axis="bottom" x="'+x(t.value)+'" y="276" text-anchor="middle">'+t.label+'</text><text class="axis-tick" data-axis="left" x="'+(L-9)+'" y="'+(y(yTicks[i].value)+4)+'" text-anchor="end">'+yTicks[i].label+'</text>').join('')+trajectory+points.map(p=>'<circle cx="'+x(p.x)+'" cy="'+y(p.y)+'" r="6" fill="#1557e8"><title>'+esc(p.l+': '+a.name+' '+num(p.x)+' / '+b.name+' '+num(p.y))+'</title></circle>').join('')+'<text x="'+(L+(w-L-R)/2)+'" y="303" text-anchor="middle">'+esc(a.name+' ('+a.unit+')')+'</text><text x="'+L+'" y="18">'+esc(b.name+' ('+b.unit+')')+'</text></svg>'+(trajectory?'<div class="legend"><span><i class="legend-dot" style="background:#1557e8"></i>점선: 확인된 기간순 연결</span></div>':'');
 }
 if(kind==='pie'){
   const values=series[0]?.values||[],total=values.reduce((a,b)=>a+(b??0),0);if(total<=0)return empty('구성비 미확인','');
   let angle=-Math.PI/2;
   const pieces=values.map((v,i)=>{if(v==null||v<=0)return '';const start=angle;angle+=2*Math.PI*v/total;const c=colors[i%colors.length];const tip='<title>'+esc(labels[i]+': '+num(v,2)+'%')+'</title>';return v/total>.999999?'<circle cx="350" cy="155" r="127" fill="'+c+'">'+tip+'</circle>':'<path d="M350 155 L'+(350+127*Math.cos(start))+' '+(155+127*Math.sin(start))+' A127 127 0 '+(angle-start>Math.PI?1:0)+' 1 '+(350+127*Math.cos(angle))+' '+(155+127*Math.sin(angle))+' Z" fill="'+c+'">'+tip+'</path>'}).join('');
   return '<svg class="chart" viewBox="0 0 700 310" role="img" aria-label="'+esc(title)+'">'+pieces+'</svg><div class="legend">'+labels.map((n,i)=>'<span><i class="legend-dot" style="background:'+colors[i%colors.length]+'"></i>'+esc(n)+' '+num(values[i],1)+'%</span>').join('')+'</div>';
 }
 if(units.length>2)return units.map(u=>v2Chart(labels,series.filter(s=>s.unit===u),title+' · '+u,kind)).join('');
 const scales=Object.fromEntries(units.map(u=>{
   const ss=series.filter(s=>s.unit===u),v=ss.flatMap(s=>s.values).filter(x=>x!=null&&Number.isFinite(x));let min=Math.min(0,...v),max=Math.max(0,...v);
   if(kind==='stack'){min=Math.min(min,...labels.map((_,i)=>ss.reduce((s,r)=>s+Math.min(0,r.values[i]??0),0)));max=Math.max(max,...labels.map((_,i)=>ss.reduce((s,r)=>s+Math.max(0,r.values[i]??0),0)))}
   if(min===max)max=min+1;return [u,{min,max}]
 }));
 const ticks=Object.fromEntries(units.map(u=>[u,chartTickLabels(scales[u].min,scales[u].max)]));
 const L=chartAxisMargin(ticks[units[0]],80),R=units.length>1?chartAxisMargin(ticks[units[1]],82):38;
 const w=Math.max(700,L+R+280),h=310,T=25,B=42,plot=w-L-R;
 const y=(v,u)=>h-B-(v-scales[u].min)/(scales[u].max-scales[u].min)*(h-T-B);
 const step=plot/Math.max(1,labels.length),x=i=>L+step*(i+.5);
 let p=[];units.forEach((u,j)=>{p.push('<text x="'+(j?w-R:L)+'" y="12" text-anchor="'+(j?'end':'start')+'">'+esc(u)+'</text>');for(const t of ticks[u]){const yy=y(t.value,u);if(!j)p.push('<line class="gridline" x1="'+L+'" x2="'+(w-R)+'" y1="'+yy+'" y2="'+yy+'"/>');p.push('<text class="axis-tick" data-axis="'+(j?'right':'left')+'" x="'+(j?w-R+8:L-8)+'" y="'+(yy+4)+'" text-anchor="'+(j?'start':'end')+'">'+t.label+'</text>')}});
 p.push(chartCategoryLabels(labels,x,w,h-15));
 const barSeries=series.filter((s,i)=>kind==='stack'||kind==='bar'&&s.unit===units[0]);
 const references=chartReferenceStrokes(series,x,(v,s)=>y(v,s.unit),s=>!barSeries.includes(s));p.push(...references);
 const stacks={};let hasCaution=false;
 series.forEach((s,j)=>{const color=s.color||colors[j%colors.length],isBar=barSeries.includes(s);
  if(!isBar){
   const paths=chartObservationPaths(s.values,x,v=>y(v,s.unit),s.breaks);
   hasCaution=hasCaution||Boolean(paths.caution);p.push(chartObservationStrokes(paths,color));
  }
  s.values.forEach((v,i)=>{if(!Number.isFinite(v))return;const titleText=esc(s.name+' '+(s.pointLabels?.[i]||labels[i])+': '+num(v,2)+' '+s.unit);
   if(isBar){const k=s.unit+':'+i+':'+(v>=0?'+':'-'),base=kind==='stack'?(stacks[k]||0):0; if(kind==='stack')stacks[k]=base+v;const bw=Math.min(32,step*.76/(kind==='stack'?1:barSeries.length)),offset=kind==='stack'?0:(barSeries.indexOf(s)-(barSeries.length-1)/2)*bw;
    p.push('<rect x="'+(x(i)+offset-bw/2)+'" y="'+Math.min(y(base,s.unit),y(base+v,s.unit))+'" width="'+Math.max(1,bw-1)+'" height="'+Math.max(.5,Math.abs(y(base,s.unit)-y(base+v,s.unit)))+'" fill="'+color+'"><title>'+titleText+'</title></rect>');
   }else{p.push('<circle cx="'+x(i)+'" cy="'+y(v,s.unit)+'" r="3" fill="'+color+'"><title>'+titleText+'</title></circle>')}
  });
 });
 return '<svg class="chart" viewBox="0 0 '+w+' '+h+'" role="img" aria-label="'+esc(title)+'">'+p.join('')+'</svg><div class="legend">'+series.map((s,i)=>'<span><i class="legend-dot" style="background:'+colors[i%colors.length]+'"></i>'+esc(s.name)+' ('+esc(s.unit)+')</span>').join('')+chartCautionLegend(hasCaution)+chartReferenceLegend(references.length>0)+'</div>';
}
function v2Card(title,labels,series,kind='line',foot='',key=title){
 const hidden=v2State.hidden.has(key);if(hidden&&!v2State.edit)return '';
 const control=v2State.edit?'<button data-v2="hide" data-value="'+esc(key)+'">'+(hidden?'표시':'숨기기')+'</button>':'';
 const vals=()=>table(['항목',...labels],series.map(s=>[s.name+' ('+s.unit+')',...s.values.map(v=>v==null?'—':num(v,2))]));
 return '<section class="v2-card '+(hidden?'v2-hidden':'')+'"><div class="v2-card-head"><h3>'+esc(title)+'</h3>'+control+'</div>'+(v2State.mode==='table'?vals():v2Chart(labels,series,title,kind)+'<details class="v2-values"><summary>수치 표</summary>'+vals()+'</details>')+(foot?'<details class="v2-foot"><summary>근거·기준</summary>'+foot+'</details>':'')+'</section>';
}
function v2FinancialCards(data,groups){
 return '<div class="v2-grid">'+groups.map(([title,keys,kind])=>{
  let series=keys.map(key=>{let m=data.metrics[key]||{label:key,unit:'',formula:'공식 값이 필요합니다.'};
   return {name:m.label,unit:v2Units(m.unit),values:data.rows.map(r=>v2Display(r.values[key],m.unit)),formula:m.formula}});
  const basis=keys.some(k=>['ebitda','ebitda_margin','net_debt_ebitda'].includes(k))?data.rows.filter(r=>r.ebitda_basis).map(r=>'<p>'+esc(r.label+' · '+r.ebitda_basis)+'</p>').join(''):'';
  return v2Card(title,data.rows.map(r=>r.label),series,kind, series.map(s=>'<p>'+esc(s.name+': '+s.formula)+'</p>').join('')+basis,state.route+'-'+title)
 }).join('')+'</div>';
}
function v2FinancialTable(d,keys){return table(['항목',...d.rows.slice(-5).map(r=>r.label)],keys.map(k=>[d.metrics[k]?.label||k,...d.rows.slice(-5).map(r=>r.valuation_unavailable?.[k]||v2Amount(r.values[k],d.metrics[k]?.unit))]))}
function v2Proof(d){const ids=[...new Set(d.rows.flatMap(r=>r.source_ids))];return '<details class="panel v2-proof"><summary>재무 공시 근거 · '+ids.length+'건</summary><div class="panel-body">'+ids.map(sourceBtn).join(' ')+'</div></details>'}
function v2Evidence(item,data){return (item?.evidence_ids||[]).map(id=>data.evidence?.[id]?.document_id).filter(Boolean).map(sourceBtn).join(' ')}
function v2BusinessGroup(data,key){
 let group=data.business?.find(g=>g.key===key);if(key==='segment'){const product=data.business?.find(g=>g.key==='product'),segmentLatest=group?.years.findLast(y=>y.rows.length),productLatest=product?.years.findLast(y=>y.rows.length);if(productLatest&&(!segmentLatest||segmentLatest.rows.length<=1&&productLatest.rows.length>1&&String(productLatest.year)>=String(segmentLatest.year)))group=product}if(!group)return empty('수치 미확인','');
 let years=group.years.map(y=>({...y,rows:y.rows.map(r=>({...r,rawName:r.name,name:r.series_name||r.name}))}));let latest=years.findLast(y=>y.rows.length)||years.at(-1);if(!latest)return empty('수치 미확인','');
 let names=[...new Set(years.flatMap(y=>y.rows.map(r=>r.name)))],labels=years.map(y=>String(y.year));
 if(v2State.category&&names.includes(v2State.category))names=names.filter(n=>n===v2State.category);
 const signed=latest.rows.some(r=>r.contribution_share!=null),shareValue=r=>signed?r?.contribution_share:r?.share;
 const nameLinks=chartBusinessNameLinks(years);
 const lines=field=>names.map(n=>({name:n,unit:field==='share'?'%':'억원',referenceLinks:nameLinks.get(n)||[],breaks:years.map(y=>!y.joined),values:years.map(y=>{let r=y.rows.find(x=>x.name===n),v=field==='share'?shareValue(r):r?.revenue?.value;return v==null?null:field==='share'?v:v/1e8})}));
 const latestRows=latest.rows.filter(r=>names.includes(r.name));const share=latestRows.map(shareValue),amount=latestRows.map(r=>r.revenue?.value==null?null:r.revenue.value/1e8);
 if(!names.length)return empty('사업별 수치 미확인',latest.status||'공시 표와 재무 매출 합계 검증 필요');
 const title=group.label,proof='<p>'+esc(latest.basis||'')+' · '+esc(latest.status||'')+'</p>'+v2Evidence(latest.total,data);
 const pie=signed?v2Card(title+' 연결 매출 대비 기여 ('+latest.year+')',latestRows.map(r=>r.name),[{name:'기여 비율',unit:'%',values:share}],'bar','내부거래 제거 전 매출과 조정의 연결 매출 대비 비율입니다. '+proof):share.every(v=>v!=null)&&share.length&&Math.abs(share.reduce((a,b)=>a+b,0)-100)<.01?v2Card(title+' 매출액 비중 ('+latest.year+')',latestRows.map(r=>r.name),[{name:'구성비',unit:'%',values:share}],'pie',proof):'<section class="v2-card"><div class="v2-card-head"><h3>'+esc(title)+' 매출액 비중</h3></div>'+empty('구성비 미확인','')+'</section>';
 const series=lines('revenue'),shares=lines('share');
 return '<div class="v2-controls v2-category"><label>분류 <select id="v2-category"><option value="">전체</option>'+[...new Set(years.flatMap(y=>y.rows.map(r=>r.name)))].map(n=>'<option '+(v2State.category===n?'selected':'')+'>'+esc(n)+'</option>').join('')+'</select></label><button data-v2="category">적용</button></div><div class="v2-grid">'+pie+
 v2Card(title+' 매출액 ('+latest.year+')',latestRows.map(r=>r.name),[{name:'매출액',unit:'억원',values:amount}],'bar',proof)+
 v2Card(title+' 매출액 합계',labels,series,'stack',proof)+v2Card(title+' 매출액 추이',labels,series,'line',proof)+
 (signed?v2Card(title+' 연결 매출 대비 기여 추이',labels,shares,'line',proof):v2Card(title+' 매출액 비중 합계',labels,shares,'stack',proof)+v2Card(title+' 매출액 비중 추이',labels,shares,'line',proof))+
 v2Card(title+' 매출액 비교',names,years.slice(-5).map(y=>({name:String(y.year),unit:'억원',values:names.map(n=>{let v=y.rows.find(r=>r.name===n)?.revenue?.value;return v==null?null:v/1e8})})),'bar',proof)+'</div>'+panel('공시값 검증',table(['연도','분류','매출액','비중 / 연결 매출 대비 기여','공시 기준','근거'],years.flatMap(y=>y.rows.map(r=>[esc(y.year),esc(r.rawName||r.name),esc(v2Amount(r.revenue?.value,'원')),esc(v2Amount(r.share??r.contribution_share,'%')),esc(y.basis),v2Evidence(r.revenue,data)])),true));
}
function v2Operations(data,tab){
 const years=data.operations||[],labels=years.map(y=>String(y.year));
 if(tab==='연구개발비'){
  const rd=(k,unit)=>({name:data.rd_labels?.[k]||k,unit,values:years.map(y=>{let v=k==='rd_ratio'&&!y.rd_ratio_verified?null:y.rd[k]?.value;return v==null?null:unit==='억원'?v/1e8:v})});
  return '<div class="v2-grid">'+v2Card('연구개발비 및 매출액 대비 비율 (연간)',labels,[rd('rd_total','억원'),rd('rd_ratio','%')],'bar','공시 비율의 연결·별도 기준은 원문 확인')+
  v2Card('연구개발비 구성',labels,[rd('rd_total','억원'),rd('rd_personnel','억원'),rd('rd_materials','억원'),rd('rd_depreciation','억원'),rd('rd_subsidy','억원')],'bar','보조금은 공시 표시 부호 그대로')+
  v2Card('회계처리: 비용화·자산화',labels,[rd('rd_expense','억원'),rd('rd_capitalized','억원')],'bar')+'</div>'+panel('연구개발비 원문',table(['연도','항목','공시값','검증 기준','근거'],years.flatMap(y=>Object.entries({...y.rd_review,...y.rd}).map(([k,r])=>[esc(y.year),esc(data.rd_labels?.[k]||k),esc(v2Amount(r.value,k==='rd_ratio'?'%':'원')),esc(y.rd_status||'공시 자료'),v2Evidence(r,data)])),true));
 }
 return v2Production(data);
}
function v2Production(data){
 const years=data.production_series??data.operations??[],labels=years.map(y=>String(y.year));
 const key=r=>JSON.stringify([r.branch,r.product,r.site||'']);
 const main=r=>r.method!=='대체 공시';
 const all=years.flatMap(y=>y.production||[]),primary=all.filter(main);
 const groups=new Map(primary.map(r=>[key(r),r]));
 const names=new Map([...groups].map(([k,r])=>[k,[r.branch,r.product!==r.branch&&([...groups.values()].filter(x=>x.branch===r.branch&&(x.site||'')===(r.site||'')).length>1)?r.product:'',r.site].filter(Boolean).join(' · ')]));
 const get=(y,k,metric,unit)=>y.production?.find(r=>main(r)&&key(r)===k&&r.metric===metric&&(!unit||r.unit===unit))?.value??null;
 const ratios=[...groups].filter(([k])=>primary.some(r=>key(r)===k&&r.metric==='가동률')).map(([k])=>({name:names.get(k),unit:'%',values:years.map(y=>get(y,k,'가동률','%'))}));
 const basis=esc(data.production_basis||'연간 공시 기준'),cards=[];
 if(ratios.length)cards.push(v2Card('부문·사업소별 가동률 · 공시 기간',labels,ratios,'line',basis));
 for(const [k,r] of groups){
  if(r.total||r.branch==='합계')continue;
  const metrics=[...new Map(primary.filter(x=>key(x)===k).map(x=>[JSON.stringify([x.metric,x.unit]),x])).values()];
  if(!metrics.length)continue;
  cards.push(v2Card(names.get(k)+' 가동률·생산능력',labels,metrics.map(m=>({name:m.metric,unit:m.unit,values:years.map(y=>get(y,k,m.metric,m.unit))})),'bar',basis));
 }
 const raw=years.flatMap(y=>(y.production||[]).map(r=>[esc(y.year),esc(r.branch),esc(r.product),esc(r.site||'—'),esc(r.metric),esc(v2Amount(r.value,r.unit)),r.calculated!=null&&r.metric==='가동률'?esc(v2Amount(r.calculated,'%')):'—',esc(r.method||'공시'),esc(r.report_scope==='CFS'?'연결':r.report_scope==='OFS'?'별도':'미명시'),esc(r.status||r.basis),v2Evidence(r,data)]));
 const qualitative=years.flatMap(y=>(y.qualitative||[]).map(q=>[esc(y.year),esc(q.text),sourceBtn(q.document_id)]));
 const missing=data.production_basis?.includes('처리 오류')?'파싱 실패':years.some(y=>y.collected)?'원문 확인 · 정량 가동률 미확인':'원문 미확보';
 return (cards.length?'<div class="v2-grid">'+cards.join('')+'</div>':empty(qualitative.length?'외주·위탁 생산 등 정성 공시 확인':missing,'자체 생산능력 및 가동률 수치는 확인된 경우에만 표시합니다.'))+
 (qualitative.length?panel('생산 방식 · 공시 원문',table(['기간','공시 내용','근거'],qualitative,true)):'')+
 panel('생산 공시 데이터 · '+(data.production_basis||'연간'),table(['기준기간','사업부문','품목','사업소','지표','수치','검산 가동률','구분','공시 범위','확인 상태','근거'],raw,true));
}

function researchScope(scope){return scope==='CFS'?'연결':scope==='OFS'?'별도':'범위 미명시'}
function researchPeerIds(){const known=new Set((state.companies||[]).map(c=>c.id));return (v2State.researchPeers.get(state.company)||[]).filter(id=>known.has(id)&&id!==state.company).slice(0,4)}
function researchPeerControls(data){
 const selected=new Set(researchPeerIds()),peers=(state.companies||[]).filter(c=>c.id!==state.company);
 return panel('비교 기준', '<div class="panel-body"><details><summary>비교기업 선택 ('+selected.size+'/4)</summary><p class="small muted">유사한 연구개발 구조의 기업을 선택하십시오. 최소 2개 기업의 같은 연도·범위 실제 공시가 있어야 인당 비교 추정이 가능합니다. 각 기업의 연구인력 탭에서 수집한 보관 자료만 사용합니다.</p>'+
 (peers.length?'<div class="compare-company-list">'+peers.map(c=>'<label class="compare-company"><input type="checkbox" name="research-peer" value="'+esc(c.id)+'" '+(selected.has(c.id)?'checked':'')+'>'+esc(c.name)+'</label>').join('')+'</div><div class="form-line"><button data-v2="research-peers" class="primary">비교 기준 적용</button></div>':empty('비교기업 미등록','기업 검색 후 연구인력 자료를 확인하면 비교할 수 있습니다.'))+'</details>'+
 ((data.peers||[]).length?'<div class="chip-row">'+data.peers.map(p=>badge(p.name+' · 비교 가능 '+p.matched_years+'년',p.matched_years?'green':'amber')).join('')+'</div>':'')+'</div>');
}
function researchRegisteredPanel(data){
 const rows=(data.points||[]).flatMap(p=>(p.registered||[]).map(r=>[esc(r.as_of),esc(r.coverage),esc(r.institute),esc(num(r.total,0)+'명'),...['dedicated','assistant','student'].map(k=>r[k]==null?'—':esc(num(r[k],0)+'명')),esc(r.public_date),esc(r.source)]));
 const company=(state.companies||[]).find(c=>c.id===state.company)?.name||'';
 return panel('등록 연구기관·연구인력',
  (rows.length?table(['기준일','집계 범위','기관명','연구활동 인원','전담','보조','학생','공개 확인일','제공기관'],rows,true):empty('등록된 자료 없음','연구소별 공식 자료가 있으면 아래에서 등록할 수 있습니다.'))+
  (state.demo?'':'<div class="panel-body"><details><summary>공식 자료 등록 (CSV)</summary><div class="research-import-form"><p class="small muted">선택 법인: '+esc(company)+' · 동일 법인의 여러 연도·연구소를 한 파일로 등록할 수 있습니다. 연구안전정보시스템의 공표연도는 인원 기준연도보다 1년 늦습니다. 확인된 공개일이 없으면 실제 열람 확인일을 입력하십시오.</p>'+
  '<div class="form-line"><button data-v2="research-template">CSV 양식 내려받기</button><label>CSV 파일 <input type="file" id="research-csv" accept=".csv,text/csv"></label></div>'+
  '<label class="check"><input id="research-confirm" type="checkbox"> 원문 출처, 법인·집계 범위, 기준일 및 자료 이용 권한을 확인했습니다.</label>'+
  '<div class="form-line"><button data-v2="research-import" class="primary">자료 등록</button></div><p class="small muted">연구소별 자료는 전사 합계 또는 추정 기준으로 사용하지 않습니다. 법인전체는 공식 원문에 명시된 전사 연구 임직원 수만 등록하십시오. 무료 서버 재시작 시 등록 자료가 소실될 수 있으므로 CSV 원본 또는 설정의 백업 파일을 보관하십시오.</p></div></details></div>'));
}
const RESEARCH_CSV_HEADERS=['회사명','집계범위','기관명','기준일','공개확인일','전체인원','전담연구원','연구보조원','학생연구원','제공기관','원문URL'];
function researchCsvTemplate(company){
 const quote=v=>'"'+String(v).replaceAll('"','""')+'"';
 return '\uFEFF'+RESEARCH_CSV_HEADERS.join(',')+'\r\n'+[company,'연구소','','','','','','','','',''].map(quote).join(',')+'\r\n';
}
function downloadResearchTemplate(){
 const url=URL.createObjectURL(new Blob([researchCsvTemplate(companyName())],{type:'text/csv;charset=utf-8'}));
 const a=document.createElement('a');a.href=url;a.download='ARGOS_연구인력_등록양식.csv';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
async function importResearchCsv(el){
 const file=$('#research-csv')?.files?.[0],company=state.company,route=state.route;
 if(!file||!$('#research-confirm')?.checked){toast('CSV와 자료 이용 권한 확인을 먼저 완료하십시오.');return}
 if(file.size>500000){toast('CSV 파일 크기는 500KB 이하로 제한됩니다.');return}
 el.disabled=true;
 try{
  const bytes=await file.arrayBuffer();let csv;
  try{csv=new TextDecoder('utf-8',{fatal:true}).decode(bytes)}catch{csv=new TextDecoder('euc-kr',{fatal:true}).decode(bytes)}
  if(state.company!==company||state.route!==route)return;
  const result=await api('/api/v2/research-workforce/'+encodeURIComponent(company)+'/import',{csv_text:csv,confirmed:true});
  toast('연구인력 자료 등록 '+result.registered+'건 · 기존 동일 자료 '+result.duplicates+'건');
  if(state.company===company&&state.route===route)await render();
 }finally{el.disabled=false}
}
function researchWorkforcePanel(data){
 const points=data.points||[],labels=points.map(p=>String(p.year)),current=points.at(-1);
 const format=p=>p?.value==null?'미확인':num(p.value,0)+'명';
 const money=p=>p?.value==null?'—':v2Amount(p.value,'원')+' ('+researchScope(p.scope)+')';
 const status=p=>p.status==='공시'?badge('공시','green'):p.status==='등록'?badge('등록','blue'):p.status==='추정'?badge('추정','amber'):p.status==='시나리오'?badge('시나리오','amber'):badge('미확인');
 const range=p=>p.lower!=null&&p.upper!=null?num(p.lower,0)+'~'+num(p.upper,0)+'명':'—';
 const metric=(title,value,sub)=>'<div class="v2-card"><div class="v2-card-head"><h3>'+esc(title)+'</h3></div><div class="panel-body"><div class="kpi"><div class="value">'+value+'</div></div><p class="small muted">'+esc(sub)+'</p></div></div>';
 const chartSeries=[
  ...['CFS','OFS',null].map(scope=>({name:'공시 · '+researchScope(scope),unit:'명',values:points.map(p=>p.status==='공시'&&p.scope===scope?p.value:null)})),
  ...['등록','추정','시나리오'].flatMap(status=>['CFS','OFS'].map(scope=>({name:status+' · '+researchScope(scope),unit:'명',values:points.map(p=>p.status===status&&p.scope===scope?p.value:null)})))
 ].filter(s=>s.values.some(v=>v!=null));
 const summary=current?'<div class="v2-grid">'+metric(current.year+'년 연구인력',esc(format(current))+' '+status(current),researchScope(current.scope)+(current.value!=null&&current.scope&&current.scope!==data.scope?' (선택 범위와 다름)':'')+' · '+(current.as_of||'인원 기준일 미명시'))+
  metric('추정 범위',esc(range(current)),current.lower!=null?'비교 근거의 관측 최저·최고 인당 비용 적용':'범위 산출 근거가 없는 경우 미표시')+
  metric('전체 직원 대비 비중',current.share==null?'미확인':esc(num(current.share,1)+'%'),current.share!=null?(current.status==='공시'?'동일 법인·기준일 공시':current.status==='등록'?'사용자 등록 인원 기준':'추정 인원 기준'):'범위와 기준일이 일치할 때만 산출')+
  metric('공시 인당 연구개발비',current.rd_per_person==null?'미확인':esc(v2Amount(current.rd_per_person,'원')), '실제 공시 인원과 동일 범위 비용 기준')+'</div>':'';
 const chart=chartSeries.length?v2Card('연도별 연구인력 · 공시 / 등록 / 추정 / 시나리오',labels,chartSeries,'bar','서로 다른 공시 범위는 분리 표시'):empty('확인 가능한 연구인력 자료 없음','공시 또는 비교 가능한 근거 확인 후 표시합니다.');
 const rows=points.map(p=>[esc(p.year),esc(format(p)),status(p),esc(researchScope(p.scope)),esc(p.as_of||'미명시'),esc(range(p)),esc(money(p.rd_total)),esc(money(p.rd_personnel)),esc(p.method||'미확인'),esc(p.confidence||'미확인')]);
 const detail=points.filter(p=>p.samples?.length||p.source_ids?.length||p.registered?.length||p.caution||p.parse_error).slice().reverse().map(p=>'<details class="v2-values"><summary>'+esc(p.year+'년 · '+p.method)+'</summary><div class="panel-body">'+
 (p.published_at?'<p class="small muted">보관 원문 공개일: '+esc(p.published_at)+'</p>':'')+(p.benchmark_rate!=null?'<p class="small">적용 인당 기준: '+esc(v2Amount(p.benchmark_rate,'원'))+'</p>':'')+
 (p.caution?'<p class="small muted">'+esc(p.caution)+'</p>':'')+(p.range_capped?'<p class="small muted">추정 범위의 상한은 동일 범위 전체 직원 수로 제한했습니다.</p>':'')+(p.parse_error?'<p class="negative small">일부 원문 구조를 해석하지 못했습니다.</p>':'')+
 (p.samples?.length?table(['비교 근거','연도','공시 인원','비용','인당 기준','인건비 비중'],p.samples.map(s=>[s.name,s.year,s.headcount==null?'—':s.headcount+'명',s.cost==null?'—':v2Amount(s.cost,'원'),v2Amount(s.rate,'원'),s.share==null?'—':num(s.share*100,1)+'%'].map(esc)),true):'')+
 ((p.source_ids?.length||p.registered?.length)?'<div class="chip-row">'+[...new Set([...(p.source_ids||[]),...(p.registered||[]).map(r=>r.document_id)])].map(sourceBtn).join(' ')+'</div>':'')+'</div></details>').join('');
 return '<p class="small muted">'+esc(data.note||'연간 공시 및 추정 근거 기준')+'</p>'+summary+'<div class="v2-grid">'+chart+'</div>'+
  panel('연구인력 연도별 현황',table(['연도','인원','구분','공시 범위','기준일','추정 범위','연구개발비','인건비','산출 기준','신뢰도'],rows,true))+
  researchRegisteredPanel(data)+researchPeerControls(data)+panel('산출 근거 및 출처',detail||empty('산출 근거 미확인','확인 가능한 공시 원문을 기준으로 합니다.'));
}
async function researchWorkforcePage(){
 const peerQuery=researchPeerIds().map(id=>'&peer_ids='+encodeURIComponent(id)).join('');
 const data=await uiRead('/api/v2/research-workforce/'+encodeURIComponent(state.company)+'?'+v2Query()+peerQuery);
 return researchWorkforcePanel(data);
}

const V2_FIELDS={
 employees:{fo_bbm:'사업부문',sexdstn:'성별',sm:'인원수',rgllbr_co:'정규직',cnttk_co:'기간제',avrg_cnwk_sdytrn:'평균근속',fyer_salary_totamt:'급여 총액',jan_salary_am:'평균 급여',rm:'비고'},
 executives:{nm:'성명',sexdstn:'성별',ofcps:'직위',rgist_exctv_at:'등기 여부',fte_at:'상근 여부',chrg_job:'담당업무'},
 executive_pay:{se:'구분',nmpr:'인원수',pymnt_totamt:'보수 총액',psn1_avrg_pymntamt:'평균 보수',fscl_year:'사업연도',rm:'비고'},
 unregistered_pay:{se:'구분',nmpr:'인원수',fyer_salary_totamt:'급여총액',jan_salary_am:'평균급여',rm:'비고'},
 investments:{inv_prm:'법인명',frst_acqs_de:'최초 취득일',invstmnt_purps:'출자 목적',frst_acqs_amount:'최초 취득금액',bsis_blce_qy:'기초 수량',bsis_blce_qota_rt:'기초 지분율',bsis_blce_acntbk_amount:'기초 장부가액',incrs_dcrs_acqs_dsps_qy:'증감 수량',incrs_dcrs_acqs_dsps_amount:'취득·처분 금액',incrs_dcrs_evl_lstmn:'평가손익',trmend_blce_qy:'기말 수량',trmend_blce_qota_rt:'기말 지분율',trmend_blce_acntbk_amount:'기말 장부가액',recent_bsns_year_fnnr_sttus_tot_assets:'최근 총자산',recent_bsns_year_fnnr_sttus_thstrm_ntpf:'최근 당기순이익'},
 dividends:{se:'구분',stock_knd:'주식 종류',thstrm:'당기',frmtrm:'전기',lwfr:'전전기'},
 shares:{se:'구분',isu_stock_totqy:'발행할 주식 총수',now_to_isu_stock_totqy:'현재까지 발행한 주식',now_to_dcrs_stock_totqy:'현재까지 감소한 주식',istc_totqy:'발행주식 총수',tesstk_co:'자기주식수',distb_stock_co:'유통주식수'},
 major_holders:{nm:'성명',relate:'관계',stock_knd:'주식 종류',bsis_posesn_stock_co:'기초 보유수',bsis_posesn_stock_qota_rt:'기초 지분율',trmend_posesn_stock_co:'기말 보유수',trmend_posesn_stock_qota_rt:'기말 지분율',rm:'비고'}
};
const V2_DART_NAMES={employees:'직원 현황',executives:'임원 현황',executive_pay:'등기임원 보수',unregistered_pay:'미등기임원 보수',investments:'타법인 출자 현황',dividends:'배당',shares:'주식 총수',major_holders:'최대주주'};
function v2RawNumber(raw){if(raw==null||!/^[-+]?\d+(\.\d+)?$/.test(String(raw).replaceAll(',','').trim()))return null;return Number(String(raw).replaceAll(',',''))}
function v2Staff(data,financial,view="all"){
 let periods=data.employees||[],labels=periods.map(p=>p.date.slice(0,7));
 // Restrict aggregates to explicit total / non-overlapping gender rows, never count a total twice.
 const rowsFor=(p,sex)=>{let rows=p.rows.filter(r=>String(r.sexdstn||'').trim().replace(/성$/,'')===sex);let totals=rows.filter(r=>/^(합계|전체|계)$/.test(String(r.fo_bbm).trim()));return totals.length===1?totals:totals.length>1?[]:new Set(rows.map(r=>r.fo_bbm)).size===rows.length?rows:[]};
 const sum=(p,sex,k)=>{let values=rowsFor(p,sex).map(r=>v2RawNumber(r[k]));return values.length&&values.every(v=>v!=null)?values.reduce((a,b)=>a+b,0):null};
 const combine=(a,b)=>a==null||b==null?null:a+b;
 const head=sex=>periods.map(p=>sum(p,sex,'sm'));
 const salary=sex=>periods.map(p=>sum(p,sex,'fyer_salary_totamt'));
 const male=head('남'),female=head('여'),total=male.map((v,i)=>combine(v,female[i])),ms=salary('남'),fs=salary('여'),pay=ms.map((v,i)=>combine(v,fs[i]));
 const productivity=k=>periods.map((p,i)=>{const v=financial?.rows.find(r=>r.date===p.date)?.values[k];return v!=null&&total[i]>0?v/total[i]/1e4:null});
 const proof='급여 금액은 API 원표시 기준 · 단위 검증 전 환산하지 않음';
 const workforce=v2Card('직원 현황',labels,[{name:'남',unit:'명',values:male},{name:'여',unit:'명',values:female},{name:'전체',unit:'명',values:total}],'bar');
 const compensation=v2Card('직원 급여 총액 (공시 누적 기준)',labels,[{name:'남',unit:'API 금액',values:ms},{name:'여',unit:'API 금액',values:fs}],'stack',proof)+
 v2Card('기말 1인당 급여 참고치',labels,[{name:'남',unit:'API 금액',values:ms.map((v,i)=>v!=null&&male[i]>0?v/male[i]:null)},{name:'여',unit:'API 금액',values:fs.map((v,i)=>v!=null&&female[i]>0?v/female[i]:null)}],'line',proof+' · 총 급여 ÷ 기말 인원, 공시 평균과 다를 수 있음')+
 v2Card('직원 생산성',labels,[{name:'1인당 매출',unit:'만원/명',values:productivity('revenue')},{name:'1인당 영업이익',unit:'만원/명',values:productivity('operating_profit')},{name:'1인당 판매관리비',unit:'만원/명',values:productivity('sga')}],'line','별도 재무제표(연간 또는 해당 분기 누적) ÷ 해당 법인 기말 직원수');
 return '<div class="v2-grid">'+(view==='people'?workforce:view==='pay'?compensation:workforce+compensation)+'</div>'+(view==='all'?v2Executive(data):'');
}

function v2UniqueNum(rows,field){
 const vals=rows.map(r=>v2RawNumber(r[field])).filter(v=>v!=null);
 return vals.length&&new Set(vals).size===1?vals[0]:null;
}
function v2Executive(data,view="all"){
 const periods=[...new Set(['executives','executive_pay','unregistered_pay'].flatMap(k=>(data[k]||[]).map(p=>p.date)))].sort();
 const at=(key,date)=>(data[key]||[]).find(p=>p.date===date)?.rows||[];
 const names=(p,registered)=>{
  const rows=at('executives',p).filter(r=>String(r.rgist_exctv_at||'').replace(/\s/g,'').replace('이사','임원')===registered);
  if(!at('executives',p).length)return null;
  return new Set(rows.filter(r=>r.nm).map(r=>r.nm+'|'+(r.birth_ym||''))).size;
 };
 const registered=(p,k)=>{let rows=at('executive_pay',p).filter(r=>!r.fscl_year||r.fscl_year==='당기');
  let totals=rows.filter(r=>/^(합계|전체|계)$/.test(String(r.se).trim()));
  return v2UniqueNum(totals,k);
 };
 const unregistered=(p,k)=>v2UniqueNum(at('unregistered_pay',p).filter(r=>String(r.se).includes('미등기')),k);
 const labels=periods.map(p=>p.slice(0,7));
 const pay=(n,key,k)=>({name:n,unit:'API 금액',values:periods.map(p=>key==='r'?registered(p,k):unregistered(p,k))});
 const roster=v2Card('임원 현황',labels,[{name:'등기임원',unit:'명',values:periods.map(p=>names(p,'등기임원'))},{name:'미등기임원',unit:'명',values:periods.map(p=>names(p,'미등기임원'))}],'bar');
 const payCards=v2Card('임원 급여총액',labels,[pay('등기이사·감사 공시 합계','r','pymnt_totamt'),pay('미등기임원','u','fyer_salary_totamt')],'bar','공시 총액 행이 없으면 미확인 · 단위는 API 원표시')+
 v2Card('임원 평균급여',labels,[pay('등기이사·감사','r','psn1_avrg_pymntamt'),pay('미등기임원','u','jan_salary_am')],'line','명시적 평균 보수 공시값 · 단위는 API 원표시');
 return '<div class="v2-grid">'+(view==='roster'?roster:view==='pay'?payCards:roster+payCards)+'</div>';
}
function v2Shareholder(data){
 const dividends=data.dividends||[],shares=data.shares||[];
 const dividend=(pattern,p)=>p.rows.filter(r=>pattern.test(String(r.se).replaceAll(' ',''))&&(!r.stock_knd||['-','보통주'].includes(r.stock_knd)));
 const stocks=key=>shares.map(p=>v2UniqueNum(p.rows.filter(r=>/^(합계|계)$/.test(String(r.se).trim())),key));
 return '<div class="v2-grid">'+v2Card('주당 현금배당금',dividends.map(p=>p.date.slice(0,7)),[{name:'보통주',unit:'원/주',values:dividends.map(p=>v2UniqueNum(dividend(/^주당현금배당금\(원\)$/,p),'thstrm'))}],'bar')+
 v2Card('현금배당수익률·성향',dividends.map(p=>p.date.slice(0,7)),[{name:'현금배당수익률',unit:'%',values:dividends.map(p=>v2UniqueNum(dividend(/^현금배당수익률\(%\)$/,p),'thstrm'))},{name:'현금배당성향',unit:'%',values:dividends.map(p=>v2UniqueNum(dividend(/^(연결)?현금배당성향\(%\)$/,p),'thstrm'))}],'line')+
 v2Card('발행주식·자기주식·유통주식',shares.map(p=>p.date.slice(0,7)),[{name:'발행주식수',unit:'주',values:stocks('istc_totqy')},{name:'자기주식수',unit:'주',values:stocks('tesstk_co')},{name:'유통주식수',unit:'주',values:stocks('distb_stock_co')}],'line','공시 합계 행 기준')+'</div>';
}

function v2DisclosureCards(data,keys){return keys.map(key=>{const periods=data[key]||[],fields=V2_FIELDS[key];return panel(V2_DART_NAMES[key],'<div class="panel-body">'+ (periods.length?periods.map(p=>'<details '+(p===periods.at(-1)?'open':'')+'><summary>'+esc(p.date)+' · '+p.rows.length+'행</summary>'+table(Object.values(fields),p.rows.map(r=>Object.keys(fields).map(k=>r[k]??'—')))+sourceBtn(p.source_id)+'</details>').join(''):empty('수치 미확인',''))+'</div>')}).join('')}
const V2_REPORT_LABELS={'사업의개요':'사업의 개요','주요제품및서비스':'주요 제품 및 서비스','원재료및생산설비':'원재료 및 생산설비','매출및수주상황':'매출 및 수주상황','주요계약및연구개발활동':'주요 계약 및 연구개발','기타참고사항':'기타 참고사항','임원및직원등의현황':'임원 및 직원 등의 현황','임원현황':'임원 현황','직원현황':'직원 현황','임원의보수등':'임원 보수','타법인출자현황(상세)':'타법인 출자 현황 (상세)','타법인출자현황':'타법인 출자 현황','연결대상종속회사현황(상세)':'연결대상 종속회사 (상세)','연결대상종속회사현황':'연결대상 종속회사'};
function v2ReportBlocks(blocks){return (blocks||[]).map(b=>{
 if(b.type==='table')return '<div class="table-wrap"><table><tbody>'+b.rows.map(row=>'<tr>'+row.map(c=>{const tag=c.header?'th':'td';return '<'+tag+' rowspan="'+Math.max(1,Math.min(100,Number(c.rowSpan)||1))+'" colspan="'+Math.max(1,Math.min(100,Number(c.colSpan)||1))+'">'+esc(c.text)+'</'+tag+'>'}).join('')+'</tr>').join('')+'</tbody></table></div>';
 return b.type==='heading'?'<h3>'+esc(b.text)+'</h3>':'<p>'+esc(b.text)+'</p>'
 }).join('')}
function v2Originals(data,staff){
 const list=(data||[]).filter(d=>staff?/임원|직원/.test(d.section):/출자|종속회사/.test(d.section));
 if(!list.length)return '';
 const groups=[...new Set(list.map(d=>d.section))];
 return panel(staff?'임직원 공시 원문':'출자 및 연결대상 종속회사 공시 원문','<div class="panel-body v2-report-content">'+groups.map(k=>'<h3>'+esc(V2_REPORT_LABELS[k]||k)+'</h3>'+list.filter(d=>d.section===k).sort((a,b)=>b.date.localeCompare(a.date)).map((d,i)=>'<details class="v2-source-block" '+(i===0?'open':'')+'><summary>'+esc(d.date)+'</summary>'+v2ReportBlocks(d.blocks)+sourceBtn(d.source_id)+'</details>').join('')).join('')+'</div>')
}
function v2Narrative(data){
 const b=v2ReportBase(),c=v2Context(),q=c.period==='annual'?4:c.quarter;
 const years=Array.from({length:b.year-b.start_year+1},(_,i)=>b.year-i);
 const selected=data.find(s=>s.section===v2State.reportSection)||data[0];
 if(selected)v2State.reportSection=selected.section;
 return '<div class="v2-report-toolbar"><label>보고서 연도<select id="v2-report-year">'+years.map(y=>'<option '+(y===c.year?'selected':'')+'>'+y+'</option>').join('')+'</select></label><label>보고서<select id="v2-report-quarter">'+[[4,'사업보고서'],[3,'3분기'],[2,'반기'],[1,'1분기']].map(([v,n])=>'<option value="'+v+'" '+(v===q?'selected':'')+'>'+n+'</option>').join('')+'</select></label><button data-v2="report-period">조회</button></div>'+
 (selected?'<section class="v2-report"><nav class="v2-report-nav" aria-label="보고서 항목">'+data.map(s=>'<button data-v2="report-section" data-value="'+esc(s.section)+'" class="'+(s.section===selected.section?'selected':'')+'">'+esc(V2_REPORT_LABELS[s.section]||s.section)+'</button>').join('')+'</nav><div class="v2-report-heading"><div><h2>'+esc(V2_REPORT_LABELS[selected.section]||selected.section)+'</h2><small>'+esc(selected.date)+' 기준 · 공시 '+esc(selected.published_at)+'</small></div>'+sourceBtn(selected.source_id)+'</div><article class="v2-report-content">'+v2ReportBlocks(selected.blocks)+'</article></section>':empty('선택 기간 원문 미확인',''));
}
function v2IndustryResults(){return table(['통계표','기관 코드','표 코드','선택'],v2State.industryResults.map((r,i)=>[esc(r.title),esc(r.org),esc(r.table),'<button data-v2="industry-select" data-value="'+i+'">선택</button>']),true)}
function v2Industry(auto){
 const context=v2Context();
 const basis=auto.data.map(d=>'<p class="v2-industry-caption">'+esc(d.match.business.join(', ')+' → '+d.match.sector+' ('+d.match.relation+')')+'</p><div class="v2-grid">'+v2IndustryCharts([d])+'</div>').join('');
 const cross=auto.cross?.length?panel('산업 지표와 기업 성과 교차 검증','<div class="panel-body">'+table(['연도','관련 산업 지수','산업 증가율','기업 매출 증가율','괴리','영업이익률 변동','공시 연계 부문(비중 · 성장률)'],auto.cross.map(r=>[r.year,esc(r.sector+' · '+r.series)+' <a target="_blank" rel="noopener noreferrer" href="https://kosis.kr/statHtml/statHtml.do?orgId='+encodeURIComponent(r.org)+'&tblId='+encodeURIComponent(r.table)+'">통계표</a>',signedValue(r.industry_growth,'%'),signedValue(r.revenue_growth,'%'),signedValue(r.growth_gap,'%p'),signedValue(r.margin_change,'%p'),r.exposure?.length?r.exposure.map(x=>esc(x.label)+' '+num(x.share,1)+'% · '+signedValue(x.growth,'%')).join(' / '):'동일 분류 미확인']),true)+'<p class="small muted">'+esc(auto.cross[0].limitation)+'</p><details><summary>공시 수치 근거</summary>'+table(['항목','기간','수치','원문 위치','접수번호','출처'],filingEvidenceRows([...new Set(auto.cross.flatMap(r=>r.evidence_ids))],auto.cross_evidence||{}),true)+'</details></div>'):'';
 return cross+(basis||empty('사업부문 연계 업황 미확인',''))+(auto.errors?.length?'<p class="v2-industry-caption">'+esc(auto.errors.join(' · '))+'</p>':'')+
 '<details class="panel"><summary>산업지표 직접 검색</summary>'+panel('산업지표 검색 · KOSIS', '<div class="panel-body"><div class="toolbar"><input id="v2-industry-search" placeholder="광공업생산지수, 전지 등"><button data-v2="industry-search">통계표 검색</button></div><div id="v2-search-results">'+v2IndustryResults()+'</div><div class="v2-inputs"><label>기관 코드<input id="v2-org"></label><label>표 코드<input id="v2-table"></label><label>항목 코드<input id="v2-item"></label><label>분류 코드 (쉼표)<input id="v2-objects"></label><label>시작월<input id="v2-start" placeholder="YYYYMM" value="'+context.start_year+'01"></label><label>종료월<input id="v2-end" placeholder="YYYYMM" value="'+context.year+String((context.period==='annual'?4:context.quarter)*3).padStart(2,'0')+'"></label><button data-v2="kosis">조회</button></div></div>')+
 panel('경제지표 · ECOS','<div class="panel-body v2-inputs"><label>통계표 코드<input id="v2-ecos-table"></label><label>항목 코드<input id="v2-ecos-item"></label><label>주기<select id="v2-ecos-cycle"><option>M</option><option>D</option><option>Q</option><option>A</option></select></label><label>시작<input id="v2-ecos-start"></label><label>종료<input id="v2-ecos-end"></label><button data-v2="ecos">조회</button></div>')+
 '<div class="v2-grid" id="v2-industry-charts">'+v2IndustryCharts()+'</div></details>';
}
function v2IndustryCharts(data=v2State.industryData){return data.flatMap(d=>d.series?d.series.map(s=>v2Card(s.name,s.rows.map(r=>r.month),[{name:s.name,unit:s.unit||'지수',values:s.rows.map(r=>r.value)},{name:'전년동월비',unit:'%',values:s.rows.map(r=>r.yoy)}],'line',esc(d.source+' · '+(d.title||d.table)+' · '+d.note))):[v2Card(d.name,d.rows.map(r=>r.period),[{name:d.name,unit:d.unit,values:d.rows.map(r=>r.value)}],'line',esc(d.source+' · '+(d.title||d.table)+' · '+d.note))]).join('')}
async function v2Integrations(){const data=await api('/api/v2/integrations');return heading('외부 데이터 연동','키 설정과 실제 인증 성공을 별도로 관리합니다.','<button class="primary" data-v2="verify">3개 API 실제 연결 확인</button>')+panel('공식 기관',table(['기관','키 등록','정상 응답 확인일'],data.map(r=>[r.provider,r.configured?'등록':'미등록',r.verified_at||'미검증']))+'<div id="v2-verify-result" class="panel-body"></div>')}
function summaryRisk(r){
 const urgent=r.headline?.label||r.grade||'미확인';
 const events=(r.signals||[]).sort((a,b)=>b.severity-a.severity).slice(0,3);
 return panel('재무위험 현황','<div class="summary-risk"><div><span class="small muted">위험등급</span><div class="summary-risk-grade">'+debtGrade(r.integrated_grade||r.grade||'평가 유보')+'</div><strong>'+esc(urgent)+'</strong> '+(Number.isFinite(r.coverage)?'<p class="small muted">위험 산식 근거 확보율 '+num(r.coverage,1)+'%</p>':'')+(r.debt_intelligence?.bands?.[0]?.cash_gap!=null?'<p>30일 공시 확인분 부족액: '+esc(debtMoney(r.debt_intelligence.bands[0].cash_gap))+'</p>':'')+liquidityBrief(r.debt_intelligence?.dynamic)+(r.headline?.document_id?sourceBtn(r.headline.document_id):'')+'</div><div><span class="small muted">확인된 위험 신호</span>'+ (events.length?'<ul>'+events.map(e=>'<li>'+esc(e.title||e.label||e.code)+'</li>').join('')+'</ul>':'<p>확인된 신호 없음</p>')+'</div></div>','<button data-route="risk">재무위험 상세</button>');
}
function summaryBusiness(data){
 const groups=['segment','geography'].map(key=>data.business?.find(g=>g.key===key)).filter(Boolean);
 const rows=groups.flatMap(g=>{const latest=g.years.findLast(y=>y.rows?.length);return (latest?.rows||[]).map(r=>[esc(g.label),esc(latest.year),esc(r.name),esc(v2Amount(r.revenue?.value,'원')),esc(v2Amount(r.share??r.contribution_share,'%')),v2Evidence(r.revenue,data)])});
 return panel('사업별 매출 구성',table(['구분','공시 기간','사업·지역','매출액','비중 / 연결 매출 대비 기여','근거'],rows,true),'<button data-route="v2-business">사업정보</button>');
}
const PUBLIC_GROUP_TABS={
 '생산시설':'factories'
};
const AUTO_PUBLIC_GROUPS=new Set(['factories']);
const PUBLIC_GROUP_LABELS={profile:'기업개요',finance:'기관 재무정보',groups:'기업집단',factories:'생산시설',employment:'고용정보'};
async function publicDataPanel(group){
 const context=v2Context(),d=await uiRead('/api/v2/public-data/'+encodeURIComponent(context.company_id)+'/'+group+'?'+new URLSearchParams({year:context.year,start_year:context.start_year,as_of:context.as_of,demo:context.demo}));
 if(d.demo)return panel(PUBLIC_GROUP_LABELS[group],empty('가상 기업에는 외부 자료를 조회하지 않습니다.',''));
 const status={candidate:'기업 일치 확인 필요',matched:'식별정보 일치',empty:'일치 자료 미확인'};
 const notes={profile:'DART 기업개황을 보완하는 최신 기관 자료입니다.',finance:'기관 원문 단위와 재무제표 구분을 유지합니다. DART 수치를 변경하지 않습니다.',groups:'선택 사업연도의 공개년월 및 법인등록번호를 기준으로 조회합니다.',factories:'회사명으로 찾은 공장 후보입니다. 동일 법인 여부 확인 전 합산하지 않습니다.',employment:'가입 사업장과 상시인원은 공시 직원 수와 범위가 다릅니다. 국민연금 후보를 합산하거나 급여로 환산하지 않습니다.'};
 const action='<button data-v2="public-collect" data-value="'+esc(group)+'">자료 다시 수집</button>';
 let content=group==='factories'?'':panel(PUBLIC_GROUP_LABELS[group],'<p class="muted">'+esc(notes[group])+'</p>',action);
 if(typeof publicAnalysisPanel==='function')content+=publicAnalysisPanel(group,d);
 for(const {source,snapshot:s} of d.sources||[]){
  const rows=s.rows||[],fields=[...new Set(rows.flatMap(r=>Object.keys(r)))];
  const stateLabel=s.status?status[s.status]||'확인 필요':source.configured?'수집 전':'키 미설정';
  const metrics=fields.filter(k=>['종업원 수','등록 고용인원','가입자 수','상시인원','신규 취득자 수','상실 가입자 수','당월 고지금액'].includes(k));
  const other=fields.filter(k=>!metrics.includes(k));
  const body=rows.length===1&&AUTO_PUBLIC_GROUPS.has(group)?(metrics.length?uiMetrics(metrics.map(k=>[k,rows[0][k]??'—'])):'')+(other.length?table(['항목','내용'],other.map(k=>[k,rows[0][k]??'—'])):''):rows.length?table(fields,rows.map(r=>fields.map(k=>r[k]??'—'))):empty('자료 미확인','');
  const detail=(s.reference?'<p class="muted">'+esc(s.reference)+'</p>':'')+(s.last_error?'<p role="status">'+esc((s.collected_at?'기존 자료 유지 · ':'')+s.last_error)+'</p>':'')+
   (s.truncated?'<p class="muted">표시 상한 250행</p>':'')+body;
  if(group==='finance'&&typeof publicAnalysisPanel==='function'){content+=panel(source.name,'<p class="small muted">'+esc((s.identity_basis||'')+(s.collected_at?' · '+s.collected_at:''))+'</p>',badge(stateLabel,s.status==='candidate'?'amber':''));continue}
  content+=group==='factories'?uiDeferred('수집 상태 및 기관 원문 · '+source.name+' · '+stateLabel, '<div class="panel-body">'+detail+'</div>'):panel(source.name+(rows.length?' · '+rows.length+'건':''),detail,badge(stateLabel,s.status==='candidate'?'amber':''));
 }
 return content;
}
async function v2Page(preparation=""){
 const route=state.route;
 const tab=V2_TABS[route]?.includes(v2State.tabs[route])?v2State.tabs[route]:V2_TABS[route]?.[0];
 let html=v2Shell()+preparation;
 if(route==='v2-patents'){const body=await patentPage(tab);return html+body+(tab==='기술 개요'&&typeof deepOptional==='function'?await deepOptional(['research']):'')}
 if(PUBLIC_GROUP_TABS[tab])return html+await publicDataPanel(PUBLIC_GROUP_TABS[tab]);
 if(route==='v2-fundamental'&&tab==='유동성 갭'){const d=await uiRead('/api/v2/debt/'+encodeURIComponent(state.company)+'?'+new URLSearchParams({as_of:v2Context().as_of,demo:state.demo}));return html+liquidityPanel(d.dynamic,'analysis')}
 if(route==='v2-debt'){let d=await uiRead('/api/v2/debt/'+encodeURIComponent(state.company)+'?'+new URLSearchParams({as_of:v2Context().as_of,demo:state.demo}));return html+debtPanel(d,tab)}
 if(v2State.forecast&&tab!=='연구인력'&&!['v2-people','v2-disclosures','v2-debt'].includes(route))html+=panel('예상실적',empty('확정 공시만 표시','검증된 회사 전망 수치 또는 별도 컨센서스 제공자의 이용 권한이 필요합니다. 현재 추정값을 생성하지 않습니다.'));
 if(v2State.feed&&!['v2-people','v2-disclosures','v2-debt'].includes(route)){let docs=await api('/api/documents?company_id='+encodeURIComponent(state.company)+'&'+qs());html+=panel('공시 피드',table(['공개일','공시 제목','원문'],docs.slice(-15).reverse().map(d=>[esc(d.published_at.slice(0,10)),esc(d.title),sourceBtn(d.id)]),true))}
 if(route==='v2-people'){
  const c=v2Context(),body=await peoplePage(tab);
  return html+'<p class="small muted">해당 공시 법인 기준 · 직원 생산성은 별도 재무제표 기준</p>'+body;
 }
 if(route==='v2-disclosures'){
  if(tab==='매출 상세')return html+filingBusiness(await loadFilingAnalysis(),'sales');
  if(tab==='수주·투자')return html+(filingCommercial(await loadFilingAnalysis())||empty('수주·투자 자료 미확인',''));
  if(tab==='생산·연구개발')return html+filingOperations(await loadFilingAnalysis());
  if(tab==='정정 이력')return html+(revisionPanel(await loadFilingAnalysis())||empty('확인된 공시값 변경 없음','저장된 원문 기준입니다.'));
  if(tab==='임직원 원문'){const path='/api/v2/disclosures/'+encodeURIComponent(state.company)+'?'+v2Query()+'&view=staff-originals';const d=await uiRead(path);return html+staffOriginalBrowser(d.originals,path);}
  return html+v2Narrative(await uiRead('/api/v2/narrative/'+encodeURIComponent(state.company)+'?'+v2Query()));
 }
 if(route==='v2-business'){
  if(tab==='업황'){
   const key=JSON.stringify(v2Context());
   if(v2State.industryKey!==key){v2State.industryKey=key;v2State.industryResults=[];v2State.industryData=[]}
   const auto=await uiRead('/api/v2/industry/auto/'+encodeURIComponent(state.company)+'?'+v2Query());return html+v2Industry(auto)+(typeof deepOptional==='function'?await deepOptional(['industry','business']):'');
  }
  if(tab==='지분구조'){const key=JSON.stringify(v2Context());let d=await uiRead('/api/v2/ownership/'+encodeURIComponent(state.company)+'?'+v2Query());if(key!==JSON.stringify(v2Context())||state.route!=='v2-business'||v2State.tabs[route]!==tab)return html;return html+ownershipPanel(d,key)}
  if(tab==='자회사·출자'){const d=await uiRead('/api/v2/disclosures/'+encodeURIComponent(state.company)+'?'+v2Query()+'&view=investments');return html+investmentDashboard(d);}
  let d=await uiRead('/api/v2/business/'+encodeURIComponent(state.company)+'?'+v2Query()+'&view='+(tab==='가동률'?'production':'overview'));
  return html+(tab==='사업부문'||tab==='사업지역'?v2BusinessGroup(d,tab==='사업부문'?'segment':'geography'):v2Operations(d,tab))+(typeof performancePanel==='function'&&tab==='사업부문'?performancePanel(d,['business']):'')+(typeof deepPanel==='function'?deepPanel(d.deep_analysis,[tab==='연구개발비'?'research':'business'],true,d):'')+(tab==='가동률'&&typeof publicSupplement==='function'?await publicSupplement('factories',v2Context()):'')+(tab==='가동률'&&typeof deepOptional==='function'?await deepOptional(['production']):'');
 }
 if(route==='v2-shareholder'){let d=await api('/api/v2/disclosures/'+encodeURIComponent(state.company)+'?'+v2Query());return html+v2Shareholder(d.data)+v2DisclosureCards(d.data,['dividends','shares','major_holders'])}
 if(route==='v2-finance'&&tab==='공시 원문')return html+filingStatements(await loadFilingAnalysis());
 if(route==='v2-summary'){
  const cid=encodeURIComponent(state.company),query=v2Query();
  const results=await Promise.allSettled([
   uiRead('/api/v2/financial/'+cid+'?'+query),loadFilingAnalysis(),uiRead('/api/v2/business/'+cid+'?'+query+'&view=overview'),uiRead('/api/risk/'+cid+'?'+query)
  ]);
  const failed=results.filter(r=>r.status==='rejected');
  const fatal=failed.find(r=>r.reason.status===401||['server_changed','company_not_found'].includes(r.reason.code));
  if(fatal)throw fatal.reason;
  if(failed.length===results.length)throw failed[0].reason;
  const part=(index,title,display)=>results[index].status==='fulfilled'?display(results[index].value):panel(title,empty('자료 확인 실패',results[index].reason.message,'<button data-v2="retry">다시 확인</button>'));
  return html+part(1,'핵심 성과',d=>filingScorecard(d)+deepPanel(d.deep_analysis,['financial'],true,d))+part(0,'재무정보',d=>v2ProfileNotice(d)+v2FinancialCards(d,v2FinancialGroups(d,'v2-summary')))+part(3,'재무위험 현황',summaryRisk)+part(2,'사업별 매출 구성',summaryBusiness)+(results[1].status==='fulfilled'?filingCore(results[1].value,true):'')+(results[0].status==='fulfilled'?v2Proof(results[0].value):'');
 }
 let d=await uiRead('/api/v2/financial/'+encodeURIComponent(state.company)+'?'+v2Query());let groups=v2FinancialGroups(d,tab||route);html+=v2ProfileNotice(d);

 const metrics=route==='v2-valuation'&&d.statement_profile!=='financial_institution'?['market_cap','close','per','pbr','psr','pcr','ev_ebitda','ev']:[...new Set(groups.flatMap(g=>g[1]))].slice(0,7);
 if(d.non_calendar_fiscal_year&&d.period!=='annual')html+=empty('비12월 결산 기업','연간 조회에서 실제 결산월 기준 재무제표를 확인할 수 있습니다.');
 html+=panel('주요 지표',v2FinancialTable(d,metrics));
 if(route==='v2-valuation'&&d.rows.some(r=>r.period_status!=='기준일 이후'&&r.market?.market_cap==null)){
  const reasons=[...new Set(d.rows.map(r=>r.market_error).filter(Boolean))];
  html+='<details class="v2-market-status"><summary>시세 미수집 · 확인 및 재시도</summary><div><p>'+esc(reasons.join(' / ')||'해당 기간 거래자료 미확인')+'</p><button data-v2="retry">시세 다시 확인</button></div></details>';
 }
 html+=v2FinancialCards(d,groups)+v2Proof(d);
 if(route==='v2-valuation'){html+=panel('시세 기준일',table(['기준기간','실제 거래일','시장','종가(원)','시가총액(억원)','거래량','시세 확인'],d.rows.map(r=>[r.label,r.market?.date||'—',r.market?.market||'—',num(r.market?.close),r.market?.market_cap==null?'—':num(r.market.market_cap/1e8),num(r.market?.volume),esc(r.market?.market_cap_basis||(r.market?(r.market.provider==='FSC'?'금융위원회':'KRX'):r.period_status==='기준일 이후'?'기준일 이후':r.market_error||'미확인'))])))}
 if(route==='v2-finance'&&tab==='현금흐름표'){const f=await loadFilingAnalysis();html+=filingCash(f)+(typeof deepPanel==='function'?deepPanel(f.deep_analysis,['financial'],true):'')}else if(['v2-finance','v2-fundamental'].includes(route)&&typeof deepOptional==='function')html+=await deepOptional([tab==='안정성'?'risk':'financial']);
 return html;
}
async function v2WaitJob(response){
 const jid=response.job_id;toast('수집 작업 시작 · 작업 내역에서 확인할 수 있습니다.');
 // Keep UI responsive; poll only until completion or navigation/session interruption.
 const route=state.route,company=state.company;
 for(let i=0;i<180;i++){await new Promise(resolve=>setTimeout(resolve,2000));if(state.route!==route||state.company!==company)return;
  let job=await api('/api/jobs/'+jid);
  if(job.status!=='running'){if(typeof uiInvalidate==='function')uiInvalidate();const detail=job.detail||{};toast('수집 '+job.status+' · '+(detail.collected||0)+'건'+(detail.errors?.length?' / 미확인 '+detail.errors.length+'건':''));await render();if(detail.errors?.length)showModal('수집 결과',table(['확인 필요'],detail.errors.map(e=>[e])),'',null);return}
 }
 toast('수집 작업이 계속 진행 중입니다. 작업 내역에서 확인하십시오.');
}
async function v2Action(el){const action=el.dataset.v2,key=el.dataset.value;if(action==='liquidity-run'){await liquidityRun();return}
 if(action==='wacc-market'){await v2WaitJob(await api('/api/v2/market/wacc/collect',v2Context()));return}
 if(action==='deep-refresh'){await v2WaitJob(await api('/api/v2/prepare/deep?refresh=true',v2Context()));return}
 if(action==='public-open'){
  const target={factories:['v2-business','생산시설']}[key];
  if(!target)return;state.route=target[0];v2State.tabs[state.route]=target[1];v2State.category='';
 }
 else if(action==='tab'){if(!V2_TABS[state.route]?.includes(key))return;v2State.tabs[state.route]=key;v2State.category=''}
 else if(action==='research-template'){downloadResearchTemplate();return}
 else if(action==='research-import'){await importResearchCsv(el);return}
 else if(action==='research-peers'){const ids=$$('input[name="research-peer"]:checked').map(el=>el.value);if(ids.length>4){toast('비교기업은 최대 4개까지 선택하십시오.');return}v2State.researchPeers.set(state.company,ids)}
 else if(action==='report-section')v2State.reportSection=key;
 else if(action==='report-period'){v2State.reportContext={key:JSON.stringify(v2ReportBase()),year:Number($('#v2-report-year').value),quarter:Number($('#v2-report-quarter').value)};v2State.reportSection=''}
 else if(action==='mode')v2State.mode=el.textContent.trim()==='표'?'table':'chart';
 else if(action==='edit')v2State.edit=!v2State.edit;
 else if(action==='hide'){if(v2State.hidden.has(key))v2State.hidden.delete(key);else v2State.hidden.add(key)}
 else if(action==='reset')v2State.hidden.clear();
 else if(action==='feed')v2State.feed=!v2State.feed;
 else if(action==='forecast')v2State.forecast=!v2State.forecast;
 else if(action==='scope'&&['CFS','OFS'].includes(key)){$('#scope').value=key;rememberCompanyScope();await render();return}
 else if(action==='retry'){await render({refresh:true});return}
 else if(action==='category')v2State.category=$('#v2-category').value;
 else if(action==='verify'){let d=await api('/api/v2/integrations/check',{});$('#v2-verify-result').innerHTML=table(['기관','연결 결과','사유'],d.map(r=>[r.provider,r.status,r.reason||r.verified_at||'—']));return}
 else if(action==='public-factory-hint'){
  const context=v2Context();await api('/api/v2/public-factory-hint/'+encodeURIComponent(context.company_id),{park:$('#public-factory-park').value.trim(),factory_id:$('#public-factory-number').value.trim()},'PUT');
  await v2WaitJob(await api('/api/v2/public-data/collect/factories',context));return;
 }
 else if(action==='public-collect'){if(key!=='factories')return;await v2WaitJob(await api('/api/v2/public-data/collect/'+key,v2Context()));return}
 else if(action==='patent-collect'){if(![state.company,...patentPeerIds()].includes(key))return;await v2WaitJob(await api('/api/v2/patents/collect',{...v2Context(),company_id:key}));return}
 else if(action==='patent-peers'){const ids=$$('input[name=patent-peer]:checked').map(el=>el.value);if(ids.length>4){toast('비교기업은 최대 4개까지 선택하십시오.');return}patentPeersByCompany.set(state.company,ids)}
 else if(action==='market'||action==='collect-disclosure'||action==='narrative'){let endpoint=action==='market'?'/api/v2/market/collect':action==='narrative'?'/api/v2/narrative/collect':'/api/v2/disclosures/collect/'+key;await v2WaitJob(await api(endpoint,v2Context()));return}
 else if(action==='industry-search'){v2State.industryResults=await api('/api/v2/industry/search?q='+encodeURIComponent($('#v2-industry-search').value));$('#v2-search-results').innerHTML=v2IndustryResults();return}
 else if(action==='industry-select'){const r=v2State.industryResults[Number(key)];if(r){$('#v2-org').value=r.org;$('#v2-table').value=r.table;$('#v2-item').focus()}return}
 else if(action==='kosis'||action==='ecos'){let p=action==='kosis'?{org:$('#v2-org').value,table:$('#v2-table').value,item:$('#v2-item').value,objects:$('#v2-objects').value.split(',').map(x=>x.trim()).filter(Boolean),start:$('#v2-start').value,end:$('#v2-end').value}:{table:$('#v2-ecos-table').value,item:$('#v2-ecos-item').value,cycle:$('#v2-ecos-cycle').value,start:$('#v2-ecos-start').value,end:$('#v2-ecos-end').value};v2State.industryData.push(await api('/api/v2/industry/'+action,p));$('#v2-industry-charts').innerHTML=v2IndustryCharts();return}
 await render();
}

function v2PrepareKind(){
 const route=state.route,tab=V2_TABS[route]?.includes(v2State.tabs[route])?v2State.tabs[route]:V2_TABS[route]?.[0];
 if(route==='v2-patents')return ['patents'];
 if(PUBLIC_GROUP_TABS[tab]){const group=PUBLIC_GROUP_TABS[tab];return AUTO_PUBLIC_GROUPS.has(group)?['public-'+group]:[]}
 if(route==='v2-people')return tab==='급여·생산성'?['staff-employees','staff-financial']:tab==='인력 구성'?['staff-employees']:tab==='임원 보수'?['staff-pay']:['staff-executives'];
 if(route==='v2-disclosures')return tab==='임직원 원문'?['staff-originals']:tab==='사업의 내용'?['narrative']:['business'];
 if(route==='v2-business'){
  if(tab==='업황')return ['industry'];
  if(tab==='가동률')return ['production'];
  if(tab==='임직원')return ['staff'];
  if(tab==='자회사·출자')return ['investments'];
  if(tab==='지분구조')return ['ownership'];
  if(tab==='사업의 내용')return ['narrative'];
  return ['business'];
 }
 if(route==='v2-debt'||route==='v2-fundamental'&&tab==='유동성 갭')return ['debt'];
 if(route==='v2-summary')return ['business','market','debt'];
 if(route==='v2-finance'&&['현금흐름표','공시 원문'].includes(tab))return ['business','market'];
 if(['v2-valuation','v2-finance','v2-fundamental'].includes(route))return ['market'];
 return [];
}
function v2PrepareKey(kind,context=v2Context()){return kind+':'+JSON.stringify(context)}
function v2Shell(){return heading(V2_NAMES[state.route],companyName(),state.route==='v2-patents'?'<div class="v2-controls"><button data-v2="mode" class="'+(v2State.mode==='chart'?'selected':'')+'">차트</button><button data-v2="mode" class="'+(v2State.mode==='table'?'selected':'')+'">표</button><button data-v2="retry">자료 갱신</button></div>':['v2-people','v2-disclosures','v2-debt'].includes(state.route)?'<button data-v2="retry">자료 갱신</button>':v2Tools())+v2Subtabs(state.route)}
const V2_PREPARE_LABELS={deep:'심층 원인 근거','public-profile':'기업개요','public-factories':'생산시설','public-employment':'고용정보','public-finance':'기관 재무정보',patents:'특허·기술 동향','research-workforce':'연구인력·연구개발 공시',business:'사업정보',market:'재무·시세',industry:'업황',production:'생산·가동률',staff:'임직원','staff-employees':'직원','staff-executives':'경영진','staff-pay':'임원 보수','staff-originals':'임직원 원문','staff-financial':'별도 재무정보',investments:'자회사·출자',ownership:'지분구조',narrative:'사업의 내용',debt:'채무상환·공시 위험'};
function v2PreparationStatus(jobs){
 const failed=jobs.some(j=>['failed','partial','partial_or_pending','unverified'].includes(j.status));
 if(!failed)return '';
 const details=[...new Set(jobs.flatMap(j=>j.detail?.errors||[]))],results=jobs.flatMap(j=>j.detail?.results||[]);
 const unavailable=results.find(r=>r.status==='source_unavailable')?.message||details.find(e=>/일일 조회 상한|OpenDART 오류|OpenDART 연동 대기/.test(e));
 const focal=results.filter(r=>r.year===v2Context().year&&r.quarter===(v2Context().period==='annual'?4:v2Context().quarter));
 const incomplete=focal.some(r=>['partial','unverified'].includes(r.core_status)||['source_unavailable','source_error','parse_error','currency_unverified','partial','system_error','revision_pending','after_cutoff','no_data'].includes(r.status))&&!focal.some(r=>r.core_status==='complete'||(!r.core_status&&['collected','reused'].includes(r.status)));
 const scope=results.find(r=>r.status==='scope_mismatch'&&['OFS','CFS'].includes(r.available_scope))?.available_scope;
 return '<div class="v2-preparation" role="status">'+(incomplete||unavailable?'<p><strong>'+esc(incomplete?'기본 재무정보 수집 미완료':'일부 자료 수집 제한')+'</strong> · '+esc(unavailable||'원문 공시 수집 또는 검증이 완료되지 않았습니다.')+' · 미공시로 확정된 것이 아닙니다.</p>':'')+'<details><summary>일부 자료 미확인</summary>'+details.map(e=>'<p>'+esc(e)+'</p>').join('')+'</details>'+
 (scope?'<button data-v2="scope" data-value="'+scope+'">'+(scope==='OFS'?'별도':'연결')+' 재무제표 보기</button>':'')+'<button data-v2="retry">다시 확인</button></div>';

}
// Optional observers consume the existing shared preparation entry and polls.
// They neither start additional jobs nor influence collection success.
function v2NotifyActivity(entry){
 for(const observer of entry.observers||[]){try{observer(entry)}catch(_){/* progress must not break analysis */}}
}
function v2ActivityRows(kind,entry){
 const label=V2_PREPARE_LABELS[kind]||kind,status=entry?.status||'starting';
 if(status==='completed')return [{label,text:'자료 확인 완료',state:'done'}];
 if(['partial','partial_or_pending','failed','unverified','interrupted'].includes(status))return [{label,text:status==='partial'||status==='partial_or_pending'?'처리 종료 · 일부 자료 미확인':'처리 상태 또는 자료 확인 필요',state:'review'}];
 const tracks=Array.isArray(entry?.progress)?entry.progress.filter(r=>r&&typeof r.label==='string').slice(0,5):[];
 if(tracks.length)return tracks.map(r=>({
   key:kind+':'+(r.track||label),updated:r.updated||0,
   label:tracks.length>1?({financial:'재무제표',market:'거래시세',catalog:'기업 고유번호'}[r.track]||label):label,
   text:[r.period,r.label].filter(Boolean).join(' · '),
   history:Array.isArray(r.history)?r.history.slice(-6).map(x=>[x.period,x.label].filter(Boolean).join(' · ')):[],
   state:/대기 중|처리 종료/.test(r.label)?'waiting':'running'
 }));
 return [{label,text:status==='starting'?'수집 요청·저장 자료 확인 중':'서버 작업 상태 확인 중',state:status==='starting'?'waiting':'running'}];
}
function v2PrepareRequest(kind,context,refresh=false){
 const key=v2PrepareKey(kind,context),existing=v2State.prepared.get(key);
 if(existing?.promise)return existing.promise;
 const incompleteCore=existing?.detail?.results?.some(r=>['partial','unverified'].includes(r.core_status)||['source_unavailable','source_error','parse_error','currency_unverified','system_error','revision_pending','after_cutoff','no_data'].includes(r.status));
 const ttl=incompleteCore?2*60*1000:6*60*60*1000;
 if(kind!=='patents'&&!kind.startsWith('public-')&&existing&&!refresh&&!existing.error&&['completed','partial'].includes(existing.status)&&Date.now()-existing.finished<ttl)return Promise.resolve(existing);
 const entry={kind,status:'starting',finished:0};v2State.prepared.set(key,entry);
 entry.promise=(async()=>{
  try{
   const path='/api/v2/prepare/'+(kind==='staff-financial'?'financial':kind);
   let response=await api(path+(refresh?'?refresh=true':''),context),recoveries=0,polls=0;
   entry.status=response.status;entry.detail=response.detail;entry.progress=response.progress;v2NotifyActivity(entry);
   const collectedNow=['running','starting','queued','pending'].includes(entry.status);
   const deadline=Date.now()+5*60*1000;
   // A job remains pending until the server confirms a terminal result. Never
   // infer absence of data from the initial lookup or from a polling failure.
   while(['running','starting','queued','pending'].includes(entry.status)){
    if(!response.job_id)throw Error('수집 작업 번호를 확인하지 못했습니다.');
    if(Date.now()>=deadline)throw Error('수집이 계속 진행 중입니다. 다시 확인하면 기존 작업에 연결합니다.');
    // Short jobs finish promptly; longer jobs retain the existing polling rate.
    await new Promise(resolve=>setTimeout(resolve,[1000,2000][polls++]??3500));
    if(Date.now()>=deadline)throw Error('수집이 계속 진행 중입니다. 다시 확인하면 기존 작업에 연결합니다.');
    try{
     const job=await api('/api/jobs/'+response.job_id);
     if((response.operation&&job.operation!==response.operation)||(response.started_at&&job.started_at!==response.started_at)){
      const error=Error('수집 작업이 교체되었습니다.');error.status=404;throw error;
     }
     if(job.status==='interrupted'){const error=Error('수집 작업이 중단되었습니다.');error.status=404;throw error}
     entry.status=job.status;entry.detail=job.detail;entry.progress=job.progress;v2NotifyActivity(entry);
    }catch(error){
     if(error.status!==404||recoveries>=2)throw error;
     // A redeploy can erase ephemeral job IDs or reuse an old number.
     // Reconnect by the original collection context, never trust another job.
     recoveries++;
     response=await api(path,context);
     entry.status=response.status;entry.detail=response.detail;entry.progress=response.progress;v2NotifyActivity(entry);
    }
   }
   if(!['completed','failed','partial','partial_or_pending'].includes(entry.status))throw Error('수집 완료 여부를 확인하지 못했습니다.');
   if(collectedNow&&typeof uiInvalidate==='function')uiInvalidate();
   entry.finished=Date.now();return entry;
  }catch(e){entry.error=e;entry.status='unverified';entry.progress=null;v2NotifyActivity(entry);throw e}
  finally{delete entry.promise}
 })();
 return entry.promise;
}
async function v2AutoPrepare(refresh=false,context=v2Context(),kinds=v2PrepareKind(),onProgress=null){
 if(context.demo||!context.company_id||!kinds.length)return [];
 // Wait for every required source, including multi-source summary pages.
 const results=await Promise.all(kinds.map(async k=>{
  const requestContext=k.startsWith('staff')?{...context,scope:'OFS',period:context.period==='annual'?'annual':'ytd'}:context;
  let observed,observer;
  try{
   const pending=v2PrepareRequest(k,requestContext,refresh);
   if(onProgress){
    observed=v2State.prepared.get(v2PrepareKey(k,requestContext));
    observer=entry=>{try{onProgress(k,v2ActivityRows(k,entry))}catch(_){/* cosmetic only */}};
    if(observed){if(observed.promise)(observed.observers??=new Set()).add(observer);observer(observed)}
   }
   const value=await pending;if(observer)observer(value);
   return {status:'fulfilled',value};
  }
  catch(reason){
   // A login expiry or replaced server invalidates the whole context,
   // so fail fast rather than waiting for unrelated collection jobs.
   if(reason.status===401||['server_changed','company_not_found'].includes(reason.code))throw reason;
   if(observer)observer({status:'unverified'});
   return {status:'rejected',reason};
  }finally{if(observer)observed?.observers?.delete(observer)}
 }));
 const rejected=results.filter(r=>r.status==='rejected');
 if(rejected.length===results.length&&!kinds.every(k=>k==='patents'||k==='research-workforce'||k.startsWith('public-')))throw rejected[0].reason;
 return results.map((r,i)=>r.status==='fulfilled'?r.value:{kind:kinds[i],status:'unverified',detail:{errors:[(V2_PREPARE_LABELS[kinds[i]]||kinds[i])+' 수집 확인 실패: '+r.reason.message]}});
}

