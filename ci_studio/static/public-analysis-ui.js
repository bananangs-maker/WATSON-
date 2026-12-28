'use strict';
// Agency views never fill DART tables. A compact, cached preview links the
// existing business/personnel/finance pages to the automatically collected data.
const PUBLIC_SUMMARY_FIELDS=[['revenue','매출액'],['operating_profit','영업이익'],['net_income','당기순이익'],['assets','자산'],['liabilities','부채'],['equity','자본']];
function publicScope(scope){return scope==='CFS'?'연결':scope==='OFS'?'별도':'구분 미확인'}
function publicCandidate(status){return status==='candidate'?'법인 일치 확인 필요':'식별정보 일치'}
function publicOpen(group,label='상세 확인'){return '<button data-v2="public-open" data-value="'+esc(group)+'">'+esc(label)+'</button>'}
function publicSigned(value){return value==null?'미확인':(value>0?'+':'')+num(value,0)+'명'}
function publicFinanceCharts(a,compact=false,scope=null){
 const all=a.series||[];let groups=all.filter(s=>!scope||s.scope===scope);
 if(!groups.length&&compact)groups=all;
 if(!groups.length)return '';
 const result=[];
 for(const s of groups){
  const label=publicScope(s.scope)+' · '+s.currency+' · '+publicCandidate(s.status),points=s.points||[],labels=points.map(p=>String(p.year)),unit=s.currency+' 원문 단위';
  if(compact){
   const last=points.filter(p=>p.values).at(-1);if(!last)continue;
   result.push(uiMetrics([['기관 매출액',last.values.revenue==null?'미확인':num(last.values.revenue,2),last.year+'년 · '+label],['기관 영업이익',last.values.operating_profit==null?'미확인':num(last.values.operating_profit,2),unit],['기관 자산',last.values.assets==null?'미확인':num(last.values.assets,2),unit]]));continue;
  }
  const series=keys=>keys.map(k=>({name:PUBLIC_SUMMARY_FIELDS.find(x=>x[0]===k)?.[1]||k,unit,values:points.map(p=>p.values?.[k]??null)}));
  result.push('<div class="v2-grid">'+v2Card('기관 실적 · '+label,labels,series(['revenue','operating_profit','net_income']),'bar','금융위원회 · 동일 통화 및 재무제표 구분의 원문 금액')+
   v2Card('기관 재무현황 · '+label,labels,series(['assets','liabilities','equity']),'bar','금융위원회 · 동일 기준일·범위의 원문 금액')+
   v2Card('기관 영업이익률·부채비율 · '+label,labels,[{name:'영업이익률',unit:'%',values:points.map(p=>p.values?.operating_margin??null)},{name:'부채비율',unit:'%',values:points.map(p=>p.values?.debt_ratio??null)}],'line','각 비율은 같은 기관 행의 확인된 분자·분모로만 산출')+'</div>');
  if(points.some(p=>p.conflict))result.push('<p class="small muted">동일 기준의 서로 다른 원문 값이 있는 연도는 차트에서 제외했습니다.</p>');
 }
 return result.join('');
}
function publicFinanceAnalysis(d){
 const a=d.analysis||{},snap=d.sources?.find(x=>x.source.id===2)?.snapshot||{},coverage=a.coverage||[];
 let html=panel('연도별 재무 확인 범위',table(['사업연도','조회 상태','확인 행','자료 확인'],coverage.map(r=>[r.year,r.status==='matched'?'식별정보 일치':r.status==='candidate'?'법인 후보':r.status==='empty'?'자료 미확인':'수집 전',r.count,r.last_error||'—']))+
 '<p class="small muted">'+esc(a.reference||'기관 원문 금액과 공시 수치를 혼합하지 않습니다.')+'</p>');
 html+=publicFinanceCharts(a);
 if(a.rows?.length){
  const rows=a.rows.map(({year,status,row:r})=>[year,r['자료 기준일']||'—',r['재무제표 구분']||r['재무제표 구분코드']||'—',r['통화']||'—',status==='candidate'?'후보':'일치',...PUBLIC_SUMMARY_FIELDS.map(([_,k])=>r[k+' (원문 단위)']??'—')]);
  html+=panel('연도별 요약재무제표 · 원문 금액',table(['사업연도','기준일','재무제표 구분','통화','법인 일치',...PUBLIC_SUMMARY_FIELDS.map(x=>x[1])],rows));
 }
 for(const [kind,label] of [['balance','상세 재무상태표'],['income','상세 손익계산서']]){
  const s=snap.statements?.[kind]||{},rs=s.rows||[],keys=['자료 기준일','재무제표 구분','재무제표 구분코드','통화','계정과목','당기 금액 (원문 단위)','전기 금액 (원문 단위)','전전기 금액 (원문 단위)','당분기 금액 (원문 단위)','전분기 금액 (원문 단위)'];
  html+=panel(label+' · 선택 사업연도',(s.identity_basis?'<p class="small muted">'+esc(s.identity_basis)+'</p>':'')+
    (s.last_error?'<p role="status">'+esc((rs.length?'기존 자료 유지 · ':'')+s.last_error)+'</p>':'')+
    (rs.length?uiDeferred('계정과목 '+rs.length+'행 보기',table(keys,rs.map(r=>keys.map(k=>r[k]??'—')))):empty('상세 자료 미확인',''))+
    (s.truncated?'<p class="small muted">일부 계정만 표시됩니다.</p>':''));
 }
 return html;
}
function publicEmploymentAnalysis(a,compact=false){
 const workplaces=a.workplaces||[];
 let html='';
 for(const work of workplaces){
  const name=work.name||'사업장 후보',p=work.latest,points=work.history||[];
  const metrics=p?uiMetrics([['가입자 수',p.members==null?'미확인':num(p.members,0)+'명',p.month+' · 가입 사업장 후보'],['전월 대비',publicSigned(work.mom)],['전년 동월 대비',publicSigned(work.yoy)],['신규 취득',p.acquired==null?'미확인':num(p.acquired,0)+'명'],['상실',p.lost==null?'미확인':num(p.lost,0)+'명']]):empty('월별 자료 미확인','');
  if(compact&&!p)continue;
  const note='<p class="small muted">'+esc(work.address||'소재지 미확인')+' · 사업장 후보 · '+esc(a.reference||'')+'</p>';
  const labels=points.map(p=>p.month);
  const charts=!compact&&points.length?'<div class="v2-grid">'+v2Card('국민연금 가입자 추이 · '+name,labels,[{name:'가입자',unit:'명',values:points.map(p=>p.members)}],'line','국민연금 사업장 자료 · 미확인 월은 공백')+
   v2Card('신규 취득·상실 추이 · '+name,labels,[{name:'신규 취득',unit:'명',values:points.map(p=>p.acquired)},{name:'상실',unit:'명',values:points.map(p=>p.lost)}],'bar','고지기준 변동이며 실제 입사·퇴사 인원과 다를 수 있습니다.')+'</div>':'';
  html+=panel(name+' · 국민연금',note+metrics+(work.last_error?'<p role="status">'+esc(work.last_error)+'</p>':'')+charts);
 }
 if(!compact&&a.history_limited)html+=panel('월별 이력 조회 보류',empty('사업장 후보가 많습니다.','잘못된 법인 합산을 방지하기 위해 후보 목록만 표시합니다.'));
 if(compact&&a.insurance?.rows?.length){
  const r=a.insurance.rows;
  html+=panel('근로복지공단 고용보험',table(['사업장','상시인원','자료 일치'],r.slice(0,5).map(x=>[x['사업장명']||'—',x['상시인원']??'—',publicCandidate(a.insurance.status)]))+'<p class="small muted">사업장별 기관 상시인원 · DART 직원 수와 별도</p>');
 }
 return html;
}
function publicFactoryAnalysis(a,compact=false){
 const plants=a.plants||[],regions=Object.entries(a.regions||{});
 if(!plants.length)return compact?'':panel('생산시설 현황',empty('등록공장 자료 미확인','회사명으로 찾은 공장 후보가 없습니다. 수집 상태를 확인하거나 등록공장 검색을 보완하십시오.'),'<button data-v2="public-collect" data-value="factories">자료 갱신</button>');
 const metrics=uiMetrics([['등록공장 후보',num(plants.length,0)+'곳','공장관리번호 중복 제거'],['확인 지역',num(regions.length,0)+'개'],['확인 산업단지',num(a.parks?.length||0,0)+'개'],['주생산품 표기',num(a.products?.length||0,0)+'종류']]);
 const note='<p class="small muted">'+esc(a.reference||'회사명 검색 후보이며 기업의 전체 공장 수가 아닙니다.')+'</p>';
 if(compact)return metrics+note;
 const regionChart=regions.length?v2Card('지역별 확인 공장 후보',regions.map(x=>x[0]),[{name:'확인 후보',unit:'곳',values:regions.map(x=>x[1])}],'bar','공장관리번호 중복 제거 · 소재지 미확인 및 같은 번호의 주소 불일치는 제외'):'';
 const counts=field=>[...plants.reduce((m,p)=>{for(const value of new Set(p[field]||[]))if(value)m.set(value,(m.get(value)||0)+1);return m},new Map())].sort((a,b)=>b[1]-a[1]);
 const park=counts('parks'),products=counts('products');
 const distribution=(title,items)=>items.length?v2Card(title,items.map(([k])=>k),[{name:'확인 후보',unit:'곳',values:items.map(([,v])=>v)}],'bar','한 공장에 여러 항목이 표시될 수 있어 합계가 후보 수를 초과할 수 있습니다.'):'';
 const rows=plants.map(p=>[p.id,(p.addresses||[]).join(' / ')||'—',(p.parks||[]).join(' / ')||'—',(p.industries||[]).join(' / ')||'—',(p.products||[]).join(' / ')||'—',(p.registered||[]).join(' / ')||'—',(p.workers||[]).join(' / ')||'—']);
 const siteTable=table(['공장관리번호','주소','산업단지','업종','주생산품','최초 등록일','등록 고용인원'],rows);
 const list=typeof uiSearchList==='function'?uiSearchList('factory-sites','주소 · 산업단지 · 생산품 검색',plants.map(p=>({...p,search:[p.id,...(p.addresses||[]),...(p.parks||[]),...(p.industries||[]),...(p.products||[])].join(' ')})),p=>'<details class="ui-record-card"><summary><strong>'+esc((p.addresses||[])[0]||'소재지 미확인')+'</strong><small>'+esc((p.parks||[]).join(' · ')||'산업단지 미확인')+'</small></summary><div class="panel-body">'+table(['구분','확인 내용'],[['공장관리번호',p.id],['주소',(p.addresses||[]).join(' / ')||'—'],['업종',(p.industries||[]).join(' / ')||'—'],['주생산품',(p.products||[]).join(' / ')||'—'],['최초 등록일',(p.registered||[]).join(' / ')||'—'],['등록 고용인원',(p.workers||[]).join(' / ')||'—']])+'</div></details>',20):siteTable;
 return note+metrics+'<div class="v2-grid">'+regionChart+distribution('산업단지별 등록 후보',park)+distribution('주생산품별 등록 후보',products)+'</div>'+
  panel('생산거점 목록','<div class="panel-body">'+list+(a.unidentified_rows?'<p class="small muted">공장관리번호 미확인 '+esc(a.unidentified_rows)+'행은 후보 수에서 제외했습니다.</p>':'')+
  (a.truncated?'<p class="small muted">조회 행 표시 상한이 적용되었습니다.</p>':'')+'</div>','<button data-v2="public-collect" data-value="factories">자료 갱신</button>')+
  uiDeferred('생산시설 전체 수치 표',siteTable);
}
function publicAnalysisPanel(group,d){
 const a=d.analysis||{};
 if(group==='finance')return publicFinanceAnalysis(d);
 if(group==='employment')return publicEmploymentAnalysis(a);
 if(group==='factories'){
  const h=a.hint||{},optional=uiDeferred('등록공장 검색 보완', '<div class="form-row"><label>확인된 산업단지명<input id="public-factory-park" maxlength="100" value="'+esc(h.park||'')+'" placeholder="예: 여수국가산업단지"></label><label>확인된 공장관리번호<input id="public-factory-number" maxlength="30" value="'+esc(h.factory_id||'')+'"></label></div><p class="small muted">회사명 조회가 불충분할 경우 알려진 산업단지 또는 공장관리번호로 보완합니다. 번호 입력 시 번호가 우선합니다.</p><button data-v2="public-factory-hint">저장 및 수집</button>');
  return publicFactoryAnalysis(a)+optional;
 }
 return '';
}
async function publicSupplement(group,context=v2Context(),scope=null){
 if(context.demo||!context.company_id)return '';
 const label={finance:'기관 재무정보',employment:'사업장 고용 동향',factories:'등록 생산거점'}[group];
 const endpoint='/api/v2/public-insight/'+encodeURIComponent(context.company_id)+'/'+group+'?'+new URLSearchParams({year:context.year,start_year:context.start_year,as_of:context.as_of,demo:context.demo});
 try{
  const d=await uiRead(endpoint),a=d.analysis||{};
  const body=group==='finance'?publicFinanceCharts(a,true,scope):group==='employment'?publicEmploymentAnalysis(a,true):publicFactoryAnalysis(a,true);
  if(body)return panel(label,body+'<p class="small muted">기관 자료 · 기존 DART 분석에 합산하지 않습니다.</p>',publicOpen(group));
 }catch{}
 return panel(label,'<p class="small muted">별도 기관 자료에서 추가 확인할 수 있습니다.</p>',publicOpen(group,'기관 자료 확인'));
}
