'use strict';
// Reuse the dashboard layout, charts, document links and theme tokens.
function executiveValue(v,unit=''){return v==null?'미확인':num(v,1)+(unit?' '+unit:'')}
function executiveDistribution(p,key,title){
 const all=p.distributions[key]||[],known=all.filter(d=>d.label!=='미확인'),shown=known.slice(0,12);
 const missing=all.find(d=>d.label==='미확인');
 if(missing)shown.push(missing);
 const cover=p.coverage[key]||0;
 const rows=shown.map(d=>'<div class="exec-dist-row"><span>'+esc(d.label)+'</span><div class="exec-track"><i style="width:'+Math.max(0,Math.min(100,d.percent))+'%;'+(d.label==='미확인'?'opacity:.35':'')+'"></i></div><span>'+esc(d.count)+'명 · '+esc(d.percent)+'%</span></div>').join('');
 return '<section class="v2-card"><div class="v2-card-head"><h3>'+esc(title)+'</h3><span class="muted small">확인 '+cover+'/'+p.total+'명</span></div><div class="exec-dist">'+(rows||empty('공시 미확인',''))+'</div>'+(known.length>12?'<details class="v2-values"><summary>전체 분포 ('+all.length+'항목)</summary>'+table(['항목','인원','전체 대비 비중'],all.map(d=>[d.label,d.count,d.percent+'%']))+'</details>':'')+'</section>';
}
function executiveIntelligence(data){
 const points=data?.periods||[];
 if(!points.length)return panel('경영진 구성 분석',empty('임원 학력·경력 공시 미확인','수집된 임원 명단이 없습니다.'));
 const latest=points.at(-1), labels=points.map(p=>p.date.slice(0,7)), metrics=[['전체 임원',latest.total,'명',latest.total],['평균 연령',latest.average_age,'세',latest.coverage.age],['평균 재직기간',latest.average_tenure,'년',latest.coverage.tenure],['석·박사 확인 비율',latest.advanced_share,'%',latest.coverage.degree],['외부 영입 확인 비율',latest.external_share,'%',latest.coverage.origin]];
 const summary='<div class="exec-kpis">'+metrics.map(([name,v,unit,coverage])=>'<div class="exec-kpi"><span class="muted small">'+name+'</span><strong>'+esc(executiveValue(v,unit))+'</strong><span class="muted small">확인 '+coverage+'/'+latest.total+'명</span></div>').join('')+'</div>';
 const distributions=[['universities','출신 대학'],['majors','전공'],['degree','최고 확인 학위'],['origin','영입 유형'],['prior_companies','이전 근무 기업'],['specialties','담당 업무 전문성']];
 const line=(name,key,unit)=>({name,unit,values:points.map(p=>p[key]??null)});
 const trend='<div class="v2-grid">'+v2Card('경영진 구성 변화',labels,[line('전체','total','명'),line('신규 명단 진입','new','명'),line('명단 이탈','departed','명'),line('유지','retained','명')],'line','연속 공시의 성명·출생연월 비교 · 실제 선임/퇴임일과 다를 수 있음')+v2Card('평균 연령·재직기간',labels,[line('연령','average_age','세'),line('재직기간','average_tenure','년')],'line','확인된 인원만 산술평균')+v2Card('석·박사 및 외부 영입 확인 비율',labels,[line('석·박사','advanced_share','%'),line('외부 영입','external_share','%')],'line','전체 임원 대비 확인 비율 · 미확인 인원이 있어 실제 비율과 다를 수 있음')+'</div>';
 const valueList=v=>v?.length?v.join(', '):'미확인';
 const detail=points.slice().reverse().map(p=>'<details '+(p===latest?'open':'')+'><summary>'+esc(p.date)+' · '+p.total+'명</summary>'+table(['성명','직위','담당 업무','연령','재직기간','출신 대학','전공','학위','영입 유형','이전 근무 기업','공시 주요 경력'],p.people.map(x=>[x.name,x.position,x.job,executiveValue(x.age,'세'),executiveValue(x.tenure,'년'),valueList(x.universities),valueList(x.majors),x.degree,x.origin,valueList(x.prior_companies),x.career||'미확인']))+(p.source_ids||[]).filter(Boolean).map(sourceBtn).join(' ')+'</details>').join('');
 return panel('경영진 구성 분석 · '+latest.date,'<div class="panel-body"><p class="small muted">'+esc(data.method)+'</p>'+summary+'</div>')+'<div class="v2-grid">'+distributions.map(([k,t])=>executiveDistribution(latest,k,t)).join('')+'</div>'+trend+panel('임원별 학력 및 주요 경력','<div class="panel-body">'+detail+'</div>');
}
function executiveCompare(all){
 const dates=[...new Set(all.flatMap(i=>(i.staff?.executive_intelligence?.periods||[]).map(p=>p.date)))].sort();
 if(!dates.length)return panel('경영진 비교',empty('비교 가능한 임원 자료 미확인',''));
 const at=(item,date)=>item.staff?.executive_intelligence?.periods?.find(p=>p.date===date);
 const lines=(key,unit)=>all.map(i=>({name:i.company.name,unit,values:dates.map(d=>at(i,d)?.[key]??null)}));
 const last=dates.at(-1);
 const rows=all.map(i=>{const p=at(i,last);return [esc(i.company.name),esc(last),...['total','average_age','average_tenure','advanced_share','external_share'].map((k,j)=>esc(executiveValue(p?.[k],['명','세','년','%','%'][j]))),esc(p?p.coverage.degree+'/'+p.total+'명':'미확인'),esc(p?p.coverage.origin+'/'+p.total+'명':'미확인'),p?.source_id?sourceBtn(p.source_id):'—']});
 return panel('경영진 비교 · 동일 공시 기간','<div class="v2-grid">'+[['전체 임원','total','명'],['평균 연령','average_age','세'],['평균 재직기간','average_tenure','년'],['석·박사 확인 비율','advanced_share','%'],['외부 영입 확인 비율','external_share','%']].map(([title,k,u])=>compareChartCard(title,dates,lines(k,u))).join('')+'</div>'+table(['기업','공시 기간','임원','평균 연령','평균 재직기간','석·박사 확인 비율','외부 영입 확인 비율','학위 확인','영입 확인','근거'],rows,true)+'<p class="small muted">전체 임원 중 확인된 비율을 비교하며, 자료가 없는 기업은 미확인으로 표시합니다.</p>');
}
