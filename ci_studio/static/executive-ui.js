'use strict';
// Reuse the dashboard layout, charts, document links and theme tokens.
function executiveValue(v,unit=''){return v==null?'미확인':num(v,1)+(unit?' '+unit:'')}
function executiveDistribution(p,key,title){
 const all=p.distributions[key]||[],known=all.filter(d=>d.label!=='미확인'),shown=known.slice(0,12);
 const missing=all.find(d=>d.label==='미확인');
 if(missing)shown.push(missing);
 const cover=p.coverage[key]||0;
 const rows=shown.map(d=>'<div class="exec-dist-row"><span>'+esc(d.label)+'</span><div class="exec-track"><i style="width:'+Math.max(0,Math.min(100,d.percent))+'%;'+(d.label==='미확인'?'opacity:.35':'')+'"></i></div><span>'+esc(d.count)+'명 · '+esc(d.percent)+'%</span></div>').join('');
 return '<section class="v2-card"><div class="v2-card-head"><h3>'+esc(title)+'</h3><span class="muted small">확인 '+cover+'/'+p.total+'명</span></div><div class="exec-dist">'+(rows||empty('공시 미확인',''))+'</div><p class="small muted">전체 임원 대비'+(['universities','majors','prior_companies','specialties'].includes(key)?' · 복수 집계':'')+'</p>'+(known.length>12?'<details class="v2-values"><summary>전체 분포 ('+all.length+'항목)</summary>'+table(['항목','인원','전체 대비 비중'],all.map(d=>[d.label,d.count,d.percent+'%']))+'</details>':'')+'</section>';
}
const executiveUI={directory:null,originals:null};
function executiveIntelligence(data,view='all'){
 const points=data?.periods||[];
 if(!points.length)return panel('경영진 구성 분석',empty('임원 학력·경력 공시 미확인','수집된 임원 명단이 없습니다.'));
 const latest=points.at(-1), labels=points.map(p=>p.date.slice(0,7)), cover=key=>'확인 '+(latest.coverage[key]||0)+'/'+latest.total+'명';
 const metrics=[['전체 임원',latest.total,'명',latest.total],['평균 연령',latest.average_age,'세',latest.coverage.age],['평균 재직기간',latest.average_tenure,'년',latest.coverage.tenure],['석·박사 확인 비율',latest.advanced_share,'%',latest.coverage.degree],['외부 영입 확인 비율',latest.external_share,'%',latest.coverage.origin]];
 const summary='<div class="exec-kpis">'+metrics.filter((m,i)=>view==='composition'?[0,1,2,4].includes(i):view==='education'?i===3||i===4:true).map(([name,v,unit,coverage])=>'<div class="exec-kpi"><span class="muted small">'+name+'</span><strong>'+esc(executiveValue(v,unit))+'</strong><span class="muted small">확인 '+(coverage||0)+'/'+latest.total+'명</span></div>').join('')+'</div>';
 const distributions=[['universities','출신 대학'],['majors','전공'],['degree','최고 확인 학위'],['origin','영입 유형'],['prior_companies','경력 기재 기업'],['specialties','담당 업무 전문성']];
 const line=(name,key,unit)=>({name,unit,values:points.map(p=>p[key]??null)});
 const chart=(title,series,kind='line',foot='')=>v2Card(title,labels,series,kind,foot);
 const composition='<div class="v2-grid">'+chart('경영진 규모 변화',[line('전체','total','명')],'line')+chart('경영진 교체 현황',[line('신규 명단 진입','new','명'),line('명단 이탈','departed','명'),line('유지','retained','명')],'bar','연속 공시의 성명·출생연월 비교 · 실제 선임/퇴임일과 다를 수 있음')+chart('평균 연령',[line('연령','average_age','세')],'line','확인된 인원만 산술평균')+chart('평균 재직기간',[line('재직기간','average_tenure','년')],'line','확인된 인원만 산술평균 · '+(latest.tenure_basis||'공시 재직기간 기준'))+executiveDistribution(latest,'specialties','담당 업무 전문성')+executiveDistribution(latest,'origin','영입 유형')+'</div>';
 const education='<div class="v2-grid">'+['degree','universities','majors','prior_companies'].map(k=>executiveDistribution(latest,k,distributions.find(d=>d[0]===k)[1])).join('')+chart('석·박사 및 외부 영입 확인 비율',[line('석·박사','advanced_share','%'),line('외부 영입','external_share','%')],'line','전체 임원 대비 확인 비율 · 미확인 인원이 있어 실제 비율과 다를 수 있음')+'</div>';
 const basis='<details class="panel ui-secondary"><summary>집계 및 산출 기준</summary><div class="panel-body small muted">'+esc(data.method)+'</div></details>';
 const sources=(latest.source_ids||[]).filter(Boolean).map(sourceBtn).join(' ');
 if(view==='directory')return executiveDirectory(data);
 return panel((view==='education'?'학력·경력 분석':'경영진 구성 분석')+' · '+latest.date,'<div class="panel-body">'+summary+sources+'</div>')+(view==='education'?education:view==='composition'?composition:composition+education)+basis+(view==='all'?executiveDirectory(data):'');
}
function executivePersonCard(x){
 const values=v=>v?.length?v.join(', '):'미확인';
 const field=(label,value)=>'<div><dt>'+esc(label)+'</dt><dd>'+esc(value||'미확인')+'</dd></div>';
 return '<article class="exec-person"><div class="exec-person-title"><div><h3>'+esc(x.name)+'</h3><p>'+esc(x.position||'직위 미확인')+'</p></div><span class="exec-degree">'+esc(x.degree||'미확인')+'</span></div>'+
 '<p class="exec-job">'+esc(x.job||'담당 업무 미확인')+'</p><dl>'+field('연령',executiveValue(x.age,'세'))+field('재직기간',executiveValue(x.tenure,'년'))+field('출신 대학',values(x.universities))+field('전공',values(x.majors))+field('영입 유형',x.origin)+field('경력 기재 기업',values(x.prior_companies))+'</dl>'+
 '<details><summary>공시 주요 경력</summary><p class="exec-career">'+esc(x.career||'미확인')+'</p></details></article>';
}
function executiveDirectory(data){
 const periods=(data?.periods||[]).slice().reverse();if(!periods.length)return empty('임원 명단 미확인','');
 executiveUI.directory=data;
 return '<section class="panel exec-directory"><div class="panel-header"><h2>임원 명단</h2><label>공시 기간<select id="exec-directory-date">'+periods.map(p=>'<option>'+esc(p.date)+'</option>').join('')+'</select></label></div><div class="panel-body" id="exec-directory-result">'+executiveDirectoryPeriod(periods[0])+'</div></section>';
}
function executiveDirectoryPeriod(p){
 if(!p)return empty('해당 기간 미확인','');
 const items=p.people.map(x=>({...x,search:[x.name,x.position,x.job,x.degree,x.origin,...(x.universities||[]),...(x.majors||[]),...(x.prior_companies||[])].join(' ')}));
 const list=typeof uiSearchList==='function'?uiSearchList('executives','성명 · 직위 · 대학 · 전공 검색',items,executivePersonCard):items.map(executivePersonCard).join('');
 return '<div class="exec-directory-list">'+list+'</div><div class="small muted">'+(p.source_ids||[]).filter(Boolean).map(sourceBtn).join(' ')+'</div>';
}
function staffOriginalBrowser(originals,path){
 const list=(originals||[]).filter(d=>/임원|직원/.test(d.section));
 if(!list.length)return empty('임직원 공시 원문 미확인','');
 executiveUI.originals=list;executiveUI.originalPath=path;
 const dates=[...new Set(list.map(d=>d.date))].sort().reverse();
 return '<section class="panel"><div class="panel-header"><h2>임직원 공시 원문</h2><label>공시 기간<select id="staff-original-date">'+dates.map(d=>'<option>'+esc(d)+'</option>').join('')+'</select></label></div><div class="panel-body" id="staff-original-result">'+staffOriginalPeriod(list,dates[0])+'</div></section>';
}
function staffOriginalPeriod(list,date){return list.filter(d=>d.date===date).map(d=>'<details class="ui-original"><summary>'+esc(V2_REPORT_LABELS[d.section]||d.section)+'</summary><article class="v2-report-content">'+v2ReportBlocks(d.blocks)+sourceBtn(d.source_id)+'</article></details>').join('')}
if(typeof document!=='undefined')document.addEventListener('change',e=>{
 if(e.target.id==='exec-directory-date'){const p=executiveUI.directory?.periods.find(p=>p.date===e.target.value);$('#exec-directory-result').innerHTML=executiveDirectoryPeriod(p);uiEvidenceSetup($('#main'))}
 if(e.target.id==='staff-original-date')loadStaffOriginalPeriod(e.target.value);
});
async function loadStaffOriginalPeriod(date){
 const path=executiveUI.originalPath,container=$('#staff-original-result');
 if(!container)return;
 if(executiveUI.originals.filter(d=>d.date===date).some(d=>d.blocks===null)){
  container.innerHTML=loadingView('선택 기간 원문 확인 중');
  try{
   const d=await uiRead(path+'&original_date='+encodeURIComponent(date));
   if(executiveUI.originalPath!==path||$('#staff-original-date')?.value!==date||$('#staff-original-result')!==container)return;
   const rows=d.originals.filter(d=>d.date===date);
   executiveUI.originals=executiveUI.originals.map(o=>rows.find(r=>r.source_id===o.source_id)||o);
  }catch(e){
   if($('#staff-original-result')===container&&$('#staff-original-date')?.value===date){
    container.innerHTML=empty('원문 조회 실패',e.message,'<button data-staff-original-retry>다시 확인</button>');
   }return;
  }
 }
 container.innerHTML=staffOriginalPeriod(executiveUI.originals,date);uiEvidenceSetup($('#main'));
}
if(typeof document!=='undefined')document.addEventListener('click',e=>{if(e.target.closest('[data-staff-original-retry]'))loadStaffOriginalPeriod($('#staff-original-date').value)});
function executiveCompare(all){
 const dates=[...new Set(all.flatMap(i=>(i.staff?.executive_intelligence?.periods||[]).map(p=>p.date)))].sort();
 if(!dates.length)return panel('경영진 비교',empty('비교 가능한 임원 자료 미확인',''));
 const at=(item,date)=>item.staff?.executive_intelligence?.periods?.find(p=>p.date===date);
 const lines=(key,unit)=>all.map(i=>({name:i.company.name,unit,values:dates.map(d=>at(i,d)?.[key]??null)}));
 const last=dates.at(-1);
 const rows=all.map(i=>{const p=at(i,last);return [esc(i.company.name),esc(last),...['total','average_age','average_tenure','advanced_share','external_share'].map((k,j)=>esc(executiveValue(p?.[k],['명','세','년','%','%'][j]))),esc(p?p.coverage.degree+'/'+p.total+'명':'미확인'),esc(p?p.coverage.origin+'/'+p.total+'명':'미확인'),p?.source_id?sourceBtn(p.source_id):'—']});
 return panel('경영진 비교 · 동일 공시 기간','<div class="v2-grid">'+[['전체 임원','total','명'],['평균 연령','average_age','세'],['평균 재직기간','average_tenure','년'],['석·박사 확인 비율','advanced_share','%'],['외부 영입 확인 비율','external_share','%']].map(([title,k,u])=>compareChartCard(title,dates,lines(k,u))).join('')+'</div>'+table(['기업','공시 기간','임원','평균 연령','평균 재직기간','석·박사 확인 비율','외부 영입 확인 비율','학위 확인','영입 확인','근거'],rows,true)+'<p class="small muted">전체 임원 중 확인된 비율을 비교하며, 자료가 없는 기업은 미확인으로 표시합니다.</p>');
}

function peopleCounts(period){
 if(!period)return {};
 const group=sex=>{const rows=period.rows.filter(r=>String(r.sexdstn||'').trim().replace(/성$/,'')===sex),totals=rows.filter(r=>/^(합계|전체|계)$/.test(String(r.fo_bbm).trim()));
 return totals.length===1?totals:totals.length>1?[]:new Set(rows.map(r=>r.fo_bbm)).size===rows.length?rows:[]};
 const headValue=(r,key)=>{
  const value=v2RawNumber(r[key]);if(value!=null)return value;
  // A printed dash in a contract category is zero only when the stated
  // employee total reconciles exactly with the other contract category.
  if(!['rgllbr_co','cnttk_co'].includes(key)||!/^[-–—]$/.test(String(r[key]??'').trim()))return null;
  const other=v2RawNumber(r[key==='rgllbr_co'?'cnttk_co':'rgllbr_co']),total=v2RawNumber(r.sm);
  return total!=null&&other!=null&&total>=0&&total===other?0:null;
 };
 const sum=(sex,key)=>{const vals=group(sex).map(r=>headValue(r,key));return vals.length&&vals.every(v=>v!=null&&v>=0)?vals.reduce((a,b)=>a+b,0):null};
 const pair=key=>{const m=sum('남',key),f=sum('여',key);return m==null||f==null?null:m+f};
 const reported=(sex,key)=>{const rows=group(sex);return rows.length===1&&rows[0][key]!=null&&String(rows[0][key]).trim()!=='-'?String(rows[0][key]):null};
 return {male:sum('남','sm'),female:sum('여','sm'),total:pair('sm'),regular:pair('rgllbr_co'),temporary:pair('cnttk_co'),pay:pair('fyer_salary_totamt'),
 maleTenure:reported('남','avrg_cnwk_sdytrn'),femaleTenure:reported('여','avrg_cnwk_sdytrn'),maleSalary:reported('남','jan_salary_am'),femaleSalary:reported('여','jan_salary_am')};
}
function peopleEmployeeSummary(data,view,financial){
 const p=data.employees?.at(-1);if(!p)return empty('직원 공시 미확인','');
 const n=peopleCounts(p),v=k=>financial?.rows?.find(r=>r.date===p.date)?.values?.[k],prod=k=>n.total>0&&v(k)!=null?v(k)/n.total/1e4:null;
 const metrics=view==='pay'?[['급여 총액',executiveValue(n.pay,'API 금액'),'공시 누적'],['1인당 매출',executiveValue(prod('revenue'),'만원/명'),'별도 재무제표'],['1인당 영업이익',executiveValue(prod('operating_profit'),'만원/명'),'별도 재무제표']]:[['전체 직원',executiveValue(n.total,'명')],['남성',executiveValue(n.male,'명')],['여성',executiveValue(n.female,'명')],['정규직',executiveValue(n.regular,'명')],['기간제',executiveValue(n.temporary,'명')]];
 const series=(title,labels,values)=>v2Card(title,labels,[{name:'인원',unit:'명',values}],'bar');
 const employeeBreakdown=(p.rows||[]).filter(r=>r.fo_bbm&&!/^(합계|전체|계|소계|총계)$/.test(String(r.fo_bbm).trim()));
 const branches=[...new Set(employeeBreakdown.map(r=>r.fo_bbm))];
 const count=(branch,sex)=>{const rows=employeeBreakdown.filter(r=>r.fo_bbm===branch&&String(r.sexdstn||'').trim().replace(/성$/,'')===sex);return rows.length===1?v2RawNumber(rows[0].sm):null};
 const branchChart=branches.length?v2Card('사업부문별 직원 구성',branches,['남','여'].map(sex=>({name:sex,unit:'명',values:branches.map(b=>count(b,sex))})),'bar','사업부문·성별 공시 행이 유일할 때만 표시'):'';
 const charts=view==='pay'?'':'<div class="v2-grid">'+series('성별 구성',['남성','여성'],[n.male,n.female])+series('고용 형태',['정규직','기간제'],[n.regular,n.temporary])+branchChart+'</div>';
 const disclosed=view==='pay'?[['남성 공시 평균 급여',n.maleSalary??'미확인','API 원표시'],['여성 공시 평균 급여',n.femaleSalary??'미확인','API 원표시']]:[['남성 평균 근속',n.maleTenure??(p.rows.some(r=>String(r.avrg_cnwk_sdytrn||'').trim()&&!/^[-–—]$/.test(String(r.avrg_cnwk_sdytrn).trim()))?'부문별 공시':'미확인'),'공시 원표시 · 성별 합계 없으면 평균 미산출'],['여성 평균 근속',n.femaleTenure??(p.rows.some(r=>String(r.avrg_cnwk_sdytrn||'').trim()&&!/^[-–—]$/.test(String(r.avrg_cnwk_sdytrn).trim()))?'부문별 공시':'미확인'),'공시 원표시 · 성별 합계 없으면 평균 미산출']];
 return uiPeriodCaption(p.date)+uiMetrics(metrics)+uiMetrics(disclosed)+charts;
}
function peopleRaw(data,keys){return uiDeferred('기간별 상세 공시 표',v2DisclosureCards(data,keys))}
async function peoplePage(tab){
 const cid=encodeURIComponent(state.company),query=v2Query();
 const profile=['경영진 구성','학력·경력','임원 명단'].includes(tab),employee=['인력 구성','급여·생산성'].includes(tab);
 const view=profile?'executives':employee?'employees':'executive-pay';
 const d=await uiRead('/api/v2/disclosures/'+cid+'?'+query+'&view='+view);
 const data=d.data||{};
 if(profile){
  const mode=tab==='경영진 구성'?'composition':tab==='학력·경력'?'education':'directory';
  return (typeof deepPanel==='function'?deepPanel(d.deep_analysis,['governance']):'')+executiveIntelligence(d.executive_intelligence,mode)+(mode==='composition'?v2Executive(data,'roster'):'')+(mode==='directory'?peopleRaw(data,['executives']):'');
 }
 if(employee){
  let f=null,warning='';
  if(tab==='급여·생산성')try{f=await uiRead('/api/v2/financial/'+cid+'?'+qs({scope:'OFS',period:ctx().period==='annual'?'annual':'ytd',start_year:filingStartYear(ctx().year)}))}catch(e){if(e.status===401||['server_changed','company_not_found'].includes(e.code))throw e;warning=panel('생산성 자료 확인 실패',empty('급여 자료는 계속 표시합니다.',e.message,'<button data-v2="retry">다시 확인</button>'))}
  const v=tab==='인력 구성'?'people':'pay';
  return peopleEmployeeSummary(data,v,f)+warning+v2Staff(data,f,v)+peopleRaw(data,['employees']);
 }
 return v2Executive(data,'pay')+peopleRaw(data,['executive_pay','unregistered_pay']);
}
function investmentDashboard(d){
 const data=d.data||{},points=data.investments||[],p=points.at(-1);
 if(!p)return (d.originals||[]).length?v2Originals(d.originals,false):empty('출자 공시 미확인','');
 const rows=p.rows.filter(r=>r.inv_prm&&!/^(합계|계|소계|총계)$/.test(String(r.inv_prm).trim()));
 const holdings=rows.filter(r=>v2RawNumber(r.trmend_blce_qota_rt)!=null).sort((a,b)=>v2RawNumber(b.trmend_blce_qota_rt)-v2RawNumber(a.trmend_blce_qota_rt));
 const top=holdings.slice(0,10);
 const card=top.length?v2Card('기말 지분율 상위 출자처',top.map(r=>r.inv_prm),[{name:'기말 지분율',unit:'%',values:top.map(r=>v2RawNumber(r.trmend_blce_qota_rt))}],'bar','출자 공시의 지분율 기준 · 지배력 여부와 동일하지 않음'):'';
 return uiPeriodCaption(p.date)+uiMetrics([['공시 출자 행',rows.length+'건'],['지분율 확인',holdings.length+'건'],['50% 초과 지분율',holdings.filter(r=>v2RawNumber(r.trmend_blce_qota_rt)>50).length+'건','공시된 지분율 기준']])+card+
 panel('출자처 목록','<div class="panel-body">'+uiSearchList('investments','법인명 · 출자 목적 검색',rows.map(r=>({...r,search:r.inv_prm+' '+(r.invstmnt_purps||'')})),r=>'<div class="ui-doc-row"><div><strong>'+esc(r.inv_prm)+'</strong><small>'+esc(r.invstmnt_purps||'출자 목적 미확인')+'</small></div><div><strong>'+esc(executiveValue(v2RawNumber(r.trmend_blce_qota_rt),'%'))+'</strong><small>기말 지분율</small></div></div>')+sourceBtn(p.source_id)+'</div>')+uiDeferred('출자 공시 상세 표 · 원문',v2DisclosureCards(data,['investments'])+v2Originals(d.originals,false));
}
