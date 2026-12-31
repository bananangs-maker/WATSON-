'use strict';

const filingPeriods = {annual: '연간', quarter: '분기 단독', ytd: '누적', ttm: '최근 12개월'};
const notePageSize = 12;

function signedValue(value, unit, divisor = 1) {
 if (value == null) return '—';
 const display = value / divisor;
 const sign = display > 0 ? '+' : display < 0 ? '−' : '';
 return sign + num(Math.abs(display), 2) + unit;
}

function filingProofButton(key, label = '근거 보기') {
 return `<button class="textlink" data-filing-proof="${esc(key)}">${esc(label)}</button>`;
}

function filingScorecard(data) {
 return `<div class="filing-scorecard">${data.scorecard.map(row => {
  const percent = row.unit === '%';
  const divisor = percent ? 1 : 1e8;
  const unit = percent ? '%' : '억원';
  const change = signedValue(row.change, percent ? '%p' : '억원', divisor);
  const ratio = !percent && row.rate != null ? ` · ${signedValue(row.rate, '%')}` : '';
  const direction = row.change == null || row.change === 0 ? '' : row.change > 0 ? 'up' : 'down';
  const format = value => value == null ? '미확인' : num(value / divisor, 2) + unit;
  return `<article class="filing-kpi">
   <h3>${esc(row.label)}</h3><strong>${format(row.value)}</strong>
   <span class="filing-delta ${direction}">${row.change == null ? '전년 비교 미확인' : change + ratio}</span>
   <span class="muted small">전년 동기 ${format(row.previous)}</span>
   ${row.evidence_ids.length ? filingProofButton('score:' + row.metric, row.label + ' 근거') : ''}
  </article>`;
 }).join('')}</div>`;
}

function filingBridge(data) {
 const bridge = data.profit_bridge;
 if (bridge.reason) return panel('영업이익 증감 분해', `<p class="panel-body muted">${esc(bridge.reason)}</p>`);
 const bars = [{label: '전년 동기', start: 0, end: bridge.previous, amount: bridge.previous, kind: 'total', key: 'bridge:total'}];
 let level = bridge.previous;
 bridge.effects.forEach((effect, i) => {
  const end = level + effect.amount;
  bars.push({label: effect.label, start: level, end, amount: effect.amount, kind: effect.amount < 0 ? 'down' : 'up', key: 'bridge:' + i});
  level = end;
 });
 bars.push({label: '당기', start: 0, end: bridge.current, amount: bridge.current, kind: 'total', key: 'bridge:total'});
 const values = [0, ...bars.flatMap(bar => [bar.start, bar.end])];
 const min = Math.min(...values);
 const range = Math.max(...values) - min || 1;
 const position = value => (value - min) / range * 100;
 const chartHtml = bars.map(bar => `<div class="bridge-step">
   <span class="bridge-amount ${bar.kind}">${bar.kind === 'total' ? num(bar.amount / 1e8, 2) + '억원' : signedValue(bar.amount, '억원', 1e8)}</span>
   <div class="bridge-track" aria-hidden="true">
    <i class="bridge-zero" style="bottom:${position(0)}%"></i>
    <i class="bridge-bar ${bar.kind}" style="bottom:${position(Math.min(bar.start, bar.end))}%;height:${Math.abs(bar.end - bar.start) / range * 100}%"></i>
   </div>
   <div class="bridge-label">${esc(bar.label)}</div>
   ${filingProofButton(bar.key, bar.label + ' 근거')}
  </div>`).join('');
 return panel('영업이익 증감 분해', `<div class="panel-body">
  <div class="bridge-summary"><span>${esc(bridge.method)}</span><strong>영업이익 ${signedValue(bridge.change, '억원', 1e8)}</strong></div>
  <div class="bridge-scroll"><div class="filing-bridge" role="group" aria-label="전년 동기 영업이익에서 당기 영업이익까지의 증감">${chartHtml}</div></div>
  <p class="muted small">${esc(bridge.description)}</p>
 </div>`);
}

const trendColors = {revenue: '#2d72ec', operating_profit: '#128581', cfo: '#be7a20', operating_margin: '#a35bba', current_ratio: '#bd5578'};

function trendMetrics(data, mode) {
 return data.scorecard.filter(row => mode === 'index' || (mode === 'percent' ? row.unit === '%' : row.unit === '원'));
}

function trendBase(data, rows) {
 const amounts = rows.filter(row => row.unit === '원');
 const candidates = amounts.length ? amounts : rows;
 let best = 0;
 let coverage = -1;
 data.series.forEach((period, index) => {
  const count = candidates.filter(row => period.values[row.metric] > 0).length;
  if (count > coverage) { best = index; coverage = count; }
 });
 return best;
}

function filingTrend(data, mode, keys, baseIndex) {
 const rows = trendMetrics(data, mode).filter(row => keys.includes(row.metric));
 if (!rows.length) return '<p class="muted">지표를 하나 이상 선택하십시오.</p>';
 const categories = data.series.map(period => period.label);
 const base = data.series[baseIndex];
 const missingBase = [];
 const noValues = [];
 const lines = [];
 for (const row of rows) {
  const points = data.series.map(period => period.values[row.metric]);
  if (!points.some(Number.isFinite)) { noValues.push(row.label); continue; }
  const denominator = base?.values[row.metric];
  if (mode === 'index' && !(denominator > 0)) { missingBase.push(row.label); continue; }
  const values = points.map(value => !Number.isFinite(value) ? null : mode === 'index' ? value / denominator * 100 : value / (mode === 'amount' ? 1e8 : 1));
  lines.push({name: row.label, values, color: trendColors[row.metric]});
 }
 const unit = mode === 'index' ? base.label + '년 = 100' : mode === 'amount' ? '억원' : '%';
 const notes = [];
 if (missingBase.length) notes.push(missingBase.join(', ') + '의 기준연도 수치가 없거나 0 이하입니다. 금액 또는 비율 보기에서 원수치를 확인할 수 있습니다.');
 if (noValues.length) notes.push(noValues.join(', ') + ' 확인 수치가 없습니다.');
 const graph = lines.length ? chart(categories, lines, '선택 지표의 겹친 추이', unit, 'line', {reference: mode === 'index' ? 100 : 0, tight: mode === 'index', colors: lines.map(line => line.color)}) : '';
 const rawRows = rows.map(row => {
  const unit = row.unit === '%' ? '%' : '억원';
  const divisor = row.unit === '%' ? 1 : 1e8;
  return [row.label + ' (' + unit + ')', ...data.series.map(period => Number.isFinite(period.values[row.metric]) ? num(period.values[row.metric] / divisor, 2) : '—')];
 });
 return graph + notes.map(note => '<p class="muted small">' + esc(note) + '</p>').join('') +
  '<details class="filing-trend-values"><summary>기간별 원수치</summary>' + table(['회계연도', ...categories], rawRows) + '</details>';
}

function filingTrendOptions(data, mode) {
 const rows = trendMetrics(data, mode);
 const selected = rows.filter(row => mode !== 'index' || row.unit === '원');
 const baseIndex = trendBase(data, selected);
 const basePicker = mode === 'index' ? `<label class="filing-trend-control">기준연도<select id="filing-trend-base">${data.series.map((period, index) => `<option value="${index}" ${index === baseIndex ? 'selected' : ''}>${esc(period.label)}년</option>`).join('')}</select></label>` : '';
 return `<div class="filing-trend-options">${basePicker}<fieldset class="filing-trend-metrics"><legend>겹쳐 볼 지표</legend>${rows.map(row => `<label><input type="checkbox" name="filing-trend-metric" value="${esc(row.metric)}" ${selected.includes(row) ? 'checked' : ''}>${esc(row.label)}</label>`).join('')}</fieldset></div>
  <div id="filing-trend">${filingTrend(data, mode, selected.map(row => row.metric), baseIndex)}</div>`;
}

function filingInvestment(data) {
 const investment = data.investment;
 if (!investment?.length) return '';
 const series = ['cfo', 'capex', 'fcf'].map(key => investment.find(row => row.metric === key)).filter(Boolean);
 const lines = series.map(row => ({name: row.label, values: row.points.map(point => point.value == null ? null : point.value / 1e8)}))
  .filter(line => line.values.some(Number.isFinite));
 const categories = data.series.map(row => row.label);
 const graph = lines.length > 1 ? chart(categories, lines, '영업현금흐름과 투자 지출 추이', '억원', 'line', {reference:0, colors:['#2d72ec','#be7a20','#128581']}) : '';
 const rows = investment.map(row => [esc(row.label), ...row.points.map(point => {
  if (point.value == null) return '<span class="muted">—</span>';
  const text = row.unit === '%' ? num(point.value, 2) + '%' : num(point.value / 1e8, 2);
  return point.evidence_ids.length ? filingProofButton('investment:' + row.metric + ':' + point.year, text) : esc(text);
 })]);
 const missing = investment.find(row => row.metric === 'capex')?.points.at(-1)?.value == null;
 return panel('투자와 잉여현금흐름', `<div class="panel-body">${graph}
  <p class="small muted">CAPEX는 현금흐름표에 표시된 유형·무형자산 취득 지출의 합계입니다. 취득대금 선급은 별도 행에 표시합니다. FCF는 영업현금흐름에서 CAPEX를 뺀 값입니다.</p>
  
  ${missing ? '<p class="small muted">당기 유형·무형자산 취득액이 모두 확인될 때 CAPEX와 FCF를 표시합니다.</p>' : ''}
  ${table(['항목 (금액 억원)', ...categories], rows, true)}
 </div>`);
}

// Suppress repetitive editorial boilerplate, including in cached analysis.
 // This function is only used on generated analysis prose, never source quotes,
 // numerical values, evidence, disclosure coverage or contract conditions.
function compactAnalysisText(value){
 let text=String(value??'').trim();
 if(/^(공시 설명:|상위 원인 후보:)/.test(text))return text;
 if(text.startsWith('추가 확인 대상:'))return '';
 const redundant=[
  '판매량·판가·제품 믹스·원재료 사용량·연결범위 중 발생 원인은 별도 검증해야 합니다.',
  '원가 성장률 둔화만으로 원가 구조 개선을 판단하지 않습니다.',
  '미가동 설비 및 사업결합이 포함될 수 있으며 투자 실패를 뜻하지 않습니다.',
  '비율 안정과 절대 채무부담은 구분해야 합니다.',
  '자기자본 증가를 유상증자로 간주하지 않습니다.',
  '설비투자와 상각 증가의 인과는 별도 확인이 필요합니다.',
  '선제 생산·수요 둔화·평가손실 가능성은 주석으로 구분해야 합니다.',
  '회수 지연·매출 시점 변화·거래조건 변경은 구분해야 합니다.',
  '비현금 비용과 운전자본 영향을 구분해야 합니다.',
  '재고·채권의 현금화 가능성과 만기 집중은 별도 확인 대상입니다.',
  '매출과 영업이익률의 방향을 함께 확인해야 합니다.',
  '매출 변동 원인은 부문·지역·가격·물량 근거가 필요합니다.',
  '가격·물량·재고 변동 및 연결범위 변화가 섞일 수 있어 개별 비용을 이익 변동의 단독 원인으로 단정하지 않습니다.',
  '비용 증가·감소의 규모를 보여줍니다.',
  '원가·인건비 등 비용 구성의 변화입니다. 매출 증가율과 비교해 수익성에 미친 영향을 검토해야 합니다.',
  '유형자산 구성의 변화입니다. 취득·대체·처분·감가상각·환산 차이를 구분해야 하며 잔액 증가만으로 생산능력 확대를 확정할 수 없습니다.',
  '차입·만기 구조와 관련한 변화입니다. 장부금액과 계약상 원리금 현금흐름을 구분해야 합니다.',
  '지역별 사업 노출의 변화입니다. 고객 소재지·판매법인 소재지 집계 기준이 확인되기 전에는 최종 수요 지역으로 해석할 수 없습니다.',
  '사업부문 구성의 변화입니다. 내부거래 제거 전후와 중단영업·부문 재분류 여부를 함께 확인해야 합니다.',
  '채권과 회수위험 관련 변화입니다. 총액·순액·손실충당금 및 상환 여부를 구분해 확인해야 합니다.',
  '재고 관련 변화입니다. 수량 증가·원가 상승·충당금 변동의 영향은 별도 검증이 필요합니다.',
  '해당 주석의 금액이 변했습니다. 공시의 집계 기준과 변동 사유를 확인해야 합니다.',
  '해당 표와 전후 설명에서 발생 원인·일회성 여부를 확인하십시오.',
  '합계는 확인됐습니다.',
  '분석 해석은 수치 관계에 대한 조건부 설명입니다. 원인·사업 전망을 확정하지 않습니다.',
  '확률은 산출하지 않습니다.',
  '반복된 상태는 확인되나 구조적 원인 여부는 별도 검증이 필요합니다.',
  '경영 의도 및 역량은 추정하지 않습니다.',
  '최초 공시와 정정공시를 함께 확인해야 합니다.'
 ];
 for(const sentence of redundant)text=text.replaceAll(sentence,'');
 return text.replace(/\s{2,}/g,' ').trim();
}
function filingFindings(data, filter) {
 const matches = data.findings.filter(finding => filter === 'all' || finding.tone === filter);
 if (!matches.length) return '<p class="panel-body muted">이 조건에 해당하는 확인 사항이 없습니다.</p>';
 return matches.map(finding => `<details class="filing-finding ${esc(finding.tone)}">
  <summary><span class="finding-title">${esc(finding.title)}</span><span class="finding-fact">${esc(finding.fact)}</span></summary>
  <div class="finding-detail">${compactAnalysisText(finding.interpretation)?`<p><b>해석</b> ${esc(compactAnalysisText(finding.interpretation))}</p>`:''}${compactAnalysisText(finding.follow_up)?`<p><b>추가 확인</b> ${esc(compactAnalysisText(finding.follow_up))}</p>`:''}${filingProofButton('finding:' + finding.id)}</div>
 </details>`).join('');
}

function filingNoteMatches(data, query, topic, order) {
 const matches = data.note_tables.filter(note => (topic === 'all' || note.topic === topic) &&
  (note.title + ' ' + note.column + ' ' + note.rows.map(row => row.label).join(' ')).toLowerCase().includes(query.toLowerCase()));
 if (order === 'filing') return matches;
 const size = note => note.rows.reduce((max, row) => row.change == null ? max : Math.max(max, Math.abs(row.change)), -1);
 return matches.map(note => ({note, size: size(note)})).sort((a, b) => b.size - a.size).map(item => item.note);
}

function filingNoteResults(matches, limit) {
 if (!matches.length) return empty('해당 주석이 없습니다.', '검색어 또는 분류를 바꿔 확인하십시오.');
 const cards = matches.slice(0, limit).map(note => {
  const rows = note.rows;
  const strongest = rows.reduce((best, row) => row.change != null && (!best || Math.abs(row.change) > Math.abs(best.change)) ? row : best, null);
  return `<details class="panel filing-note">
   <summary><span class="finding-title">${esc(note.title)}${note.column ? ' · ' + esc(note.column) : ''}</span>
   <span class="small muted">${rows.length}개 항목${strongest ? ' · ' + esc(strongest.label) + ' ' + signedValue(strongest.change, '억원', 1e8) : ''}</span></summary>
   ${strongest?'<div class="ui-note-highlight"><span>변동 규모 최대 항목 · '+esc(strongest.label)+'</span><strong>'+esc(signedValue(strongest.change,'억원',1e8))+'</strong></div>':''}
   ${table(['항목', ...note.periods.map(String), '증감액', '증감률', '당기 구성비', '근거'], rows.map(row => [
    esc(row.label), ...row.values.map(value => metric(value, '')), signedValue(row.change, '', 1e8),
    signedValue(row.rate, '%'), row.shares[1] == null ? '—' : num(row.shares[1]) + '%',
    row.evidence_id ? `<button class="textlink" data-evidence="${esc(row.evidence_id)}">원문 셀</button>` : ''
   ]), true)}
   <div class="panel-body small muted">금액 억원 · ${esc(note.status)} · ${note.checks.map(esc).join(' / ')} · ${note.source_ids.map(sourceBtn).join(' ')}</div>
  </details>`;
 }).join('');
 return `<p class="small muted" role="status">${matches.length}개 중 ${Math.min(limit, matches.length)}개 표시</p>` + cards +
  (matches.length > limit ? `<button data-note-more="${limit + notePageSize}">주석 더 보기</button>` : '');
}

function filingNotes(data) {
 const labels = new Map(data.coverage.topics.map(topic => [topic.key, topic.label]));
 const topics = [...new Set(data.note_tables.map(note => note.topic))];
 const counts=Object.fromEntries(topics.map(t=>[t,data.note_tables.filter(n=>n.topic===t).length]));
 const topicCards='<div class="ui-topic-grid">'+[['all','전체',data.note_tables.length],...topics.map(t=>[t,labels.get(t)||'기타',counts[t]])].map(([t,label,n])=>'<button data-note-topic="'+esc(t)+'" class="'+(t==='all'?'selected':'')+'"><span>'+esc(label)+'</span><strong>'+n+'</strong></button>').join('')+'</div>';
 return topicCards+panel('주석 찾기', `<div class="panel-body filing-filters">
  <label>검색<input id="filing-note-search" type="search" placeholder="차입금, 비용, 재고 등"></label>
  <label>분류<select id="filing-note-topic"><option value="all">전체 분류</option>${topics.map(topic => `<option value="${esc(topic)}">${esc(labels.get(topic) || '기타')}</option>`).join('')}</select></label>
  <label>정렬<select id="filing-note-order"><option value="change">금액 변동 큰 순</option><option value="filing">공시 추출 순</option></select></label>
 </div>`) + `<div id="filing-note-results">${filingNoteResults(filingNoteMatches(data, '', 'all', 'change'), notePageSize)}</div>`;
}

const FILING_STATEMENTS=[['BS','재무상태표'],['IS','손익계산서'],['CIS','포괄손익계산서'],['CF','현금흐름표']];
function filingStatementRows(data,key){
 const rows=data.statements.filter(row=>row.sj_div===key);
 return table(['계정','당기','전기','전전기','당기 누적','통화','근거'],rows.map(row=>[
    esc(row.account_nm),esc(row.thstrm_amount||'미확인'),esc(row.frmtrm_amount||'미확인'),esc(row.bfefrmtrm_amount||'미확인'),esc(row.thstrm_add_amount||'—'),esc(row.currency),sourceBtn(row.document_id)
 ]),true);
}
function filingStatements(data){
 if(!data.statements.length)return panel('전체 재무제표',empty('전체 계정 원문 미수집','재무·주석 수집 후 자동분석을 실행하십시오.'));
 const choices=FILING_STATEMENTS.filter(([k])=>data.statements.some(r=>r.sj_div===k));
 if(!choices.length)return empty('재무제표 항목 미확인','');
 const key=choices[0][0];
 return panel('전체 재무제표','<div class="panel-body"><div class="v2-report-toolbar"><label>재무제표<select id="filing-statement-kind">'+choices.map(([k,label])=>'<option value="'+k+'">'+label+'</option>').join('')+'</select></label><span class="small muted">공시의 당기·전기 표시 기준 · 금액 원</span></div><div id="filing-statement-rows">'+filingStatementRows(data,key)+'</div></div>');
}

async function loadFilingAnalysis(){
 const company=state.company,query=qs({start_year:filingStartYear(ctx().year)});
 const data=await (typeof uiRead==='function'?uiRead:api)('/api/filing-analysis/'+encodeURIComponent(company)+'?'+query);
 if(company===state.company&&query===qs({start_year:filingStartYear(ctx().year)}))state.filing=data;
 return data;
}

async function filingPage(preparation='') {
 const active=state.filingTab==='review'?'review':'notes';
 const tabs=[['notes','주석 탐색'],['review','원문·추출 검토']];
 const controls='<button data-action="analyse-filings">공시 수집</button><button data-route="reports">보고서·내보내기</button>';
 const data=await loadFilingAnalysis();
 const period=data.period==='annual'?'연간':`${data.quarter}분기 · ${filingPeriods[data.period]}`;
 const years=data.start_year===data.year?`${data.year}년`:`${data.start_year}~${data.year}년`;
 const html=heading('주석 탐색',data.company+' · '+years+' · '+(data.year-data.start_year+1)+'개년 · '+period+' · '+(data.scope==='CFS'?'연결':'별도'),controls)+
  '<nav class="analysis-tabs" aria-label="주석 탐색">'+tabs.map(([id,label])=>`<button class="${id===active?'primary':''}" aria-pressed="${id===active}" data-action="filing-${id}">${label}</button>`).join('')+'</nav>'+preparation;
 return html+(active==='review'?await notesPage():filingNotes(data));
}

function performanceAssumptions(p,financial,risk) {
 if(p.bank||!p.annual)return '';
 const value=k=>p.series?.find(r=>r.key===k)?.points?.at(-1)?.value;
 const inputs=p.advanced?.wacc_inputs||{};
 const field=(name,label,unit,autofill=false)=>'<label class="filing-trend-control">'+esc(label)+' ('+esc(unit)+')<input type="number" step="any" required name="'+name+'" '+(autofill&&Number.isFinite(inputs[name]?.value)?'value="'+inputs[name].value+'"':'placeholder="직접 입력"')+'></label>';
 let html='';
 if(financial&&Number.isFinite(value('nopat'))&&Number.isFinite(value('invested_capital_proxy'))&&value('invested_capital_proxy')>0){
  html+='<details class="filing-finding"><summary>WACC · EVA 시장 입력 및 가정 계산</summary><form data-performance-calc="wacc" data-nopat="'+value('nopat')/1e8+'" data-capital="'+value('invested_capital_proxy')/1e8+'" class="finding-detail"><p class="small muted">NOPAT 및 평균투하자본 대용치 · 자동 입력은 공시 장부 부채·이자/평균부채·유효세율 대용, 확보한 결산일 시가총액 및 시장 입력입니다. 예상 시장위험프리미엄은 직접 입력하십시오. 부채 시장가치가 있으면 대체하십시오.</p><div class="filing-scorecard">'+[['rf','무위험수익률','%'],['beta','베타','배'],['premium','시장위험프리미엄','%'],['debtRate','타인자본비용','%'],['tax','적용세율','%'],['equity','자기자본 시장가치','억원'],['debt','부채 가치','억원']].map(a=>field(...a,true)).join('')+'</div><button type="button" data-v2="wacc-market">시장 입력 수집 (최대 37개월)</button> <button type="submit">가정 계산</button><p data-calc-result role="status" class="small"></p>'+ (p.advanced?.market_status?.limitation?'<p class="small muted">'+esc(p.advanced.market_status.limitation)+'</p>':'')+(p.advanced?.market_status?.errors?.length?'<p class="small muted">'+esc(p.advanced.market_status.errors.join(' · '))+'</p>':'')+'</form></details>';
 }
 if(risk&&['revenue','operating_profit','cfo','capex'].every(k=>Number.isFinite(value(k)))){
  html+='<details class="filing-finding"><summary>손익·FCF 가정 민감도</summary><form data-performance-calc="scenario" data-sales="'+value('revenue')/1e8+'" data-op="'+value('operating_profit')/1e8+'" data-ocf="'+value('cfo')/1e8+'" data-capex="'+value('capex')/1e8+'" class="finding-detail"><p class="small muted">다른 조건 유지 가정. 판가와 판매량의 교차효과는 곱으로 반영합니다. 비용 변동과 영업현금 변동은 별도로 입력하며, 이익 변동을 현금으로 자동 가정하지 않습니다. 변동이 없으면 0 입력.</p><div class="filing-scorecard">'+[['price','평균 판매가격 변동','%'],['volume','판매량 변동','%'],['cost','영업비용 변동액','억원'],['ocf','영업현금 변동액','억원'],['capex','CAPEX 변동액','억원']].map(a=>field(...a)).join('')+'</div><button type="submit">가정 계산</button><p data-calc-result role="status" class="small"></p></form></details>';
 }
 return html;
}
function performanceAssumptionResult(kind,input,base){
 if(!Object.values(input).every(Number.isFinite))return null;
 if(kind==='wacc'){
  const {rf,beta,premium,debtRate,tax,equity,debt}=input;
  if(tax<0||tax>100||equity<0||debt<0||equity+debt<=0||!(base.capital>0))return null;
  const rate=((rf+beta*premium)*equity+debtRate*(1-tax/100)*debt)/(equity+debt);
  return {wacc:rate,eva:base.nopat-rate/100*base.capital};
 }
 if(kind==='scenario'){
  if(input.price< -100||input.volume< -100||base.capex+input.capex<0)return null;
  const revenue=base.sales*(1+input.price/100)*(1+input.volume/100);
  const profit=base.op+(revenue-base.sales)-input.cost;
  return {revenue,profit,margin:revenue>0?profit/revenue*100:null,ocf:base.ocf+input.ocf,fcf:base.ocf+input.ocf-base.capex-input.capex};
 }
 return null;
}
document.addEventListener('submit',event=>{
 const form=event.target.closest('[data-performance-calc]');if(!form)return;
 event.preventDefault();
 const input={};for(const [k,v] of new FormData(form)){input[k]=String(v).trim()===''?NaN:Number(v);}
 const base={};for(const [k,v] of Object.entries(form.dataset))if(k!=='performanceCalc')base[k]=Number(v);
 const result=performanceAssumptionResult(form.dataset.performanceCalc,input,base),target=form.querySelector('[data-calc-result]');
 if(!result){target.textContent='유효한 가정을 모두 입력하십시오.';return;}
 if('wacc' in result)target.textContent='가정 결과 · WACC '+num(result.wacc,2)+'% · EVA '+num(result.eva,2)+'억원 (추정)';
 else target.textContent='가정 결과 · 매출 '+num(result.revenue,2)+'억원 · 영업이익 '+num(result.profit,2)+'억원 · 영업이익률 '+(result.margin==null?'미산출':num(result.margin,2)+'%')+' · OCF '+num(result.ocf,2)+'억원 · FCF '+num(result.fcf,2)+'억원';
});

function performancePanel(data, domains=['financial','risk','business','production']){
 const p=data?.performance;if(!p)return '';
 const ev=data.evidence||{};
 const money=(v,u)=>v==null?'미확인':num(v/(u==='원'?1e8:1),2)+(u==='원'?'억원':u==='%p'?'%':u);
 const change=(v,u)=>v==null?'미확인':signedValue(v,u==='원'?'억원':u,u==='원'?1e8:1);
 const source=(refs)=>{const unique=[...new Set((refs||[]).filter(id=>ev[id]))];
  return unique.length?'<details><summary class="small muted">산식 입력 근거 · '+unique.length+'개</summary>'+table(['항목','기간','원문 수치','원문 위치','접수번호','출처'],filingEvidenceRows(unique,ev),true)+'</details>':''};
 const financial=domains.includes('financial'),risk=domains.includes('risk'),business=domains.includes('business'),production=domains.includes('production');
 const cashNames=['영업현금흐름','FCF','재무활동현금흐름','투자활동현금흐름','순차입금'];
 const domain=b=>b.domain||(cashNames.includes(b.label)?'risk':'financial');
 const selected=(p.bridges||[]).filter(b=>domains.includes(domain(b))||(financial&&domain(b)==='business'));
 const input=(e,key)=>e.input?money(e.input[key],e.input.unit):'—';
 const factorTree=(effects,unit)=>'<div class="variance-tree">'+effects.map(e=>'<details class="filing-finding"><summary><span class="finding-title">'+esc(e.label)+'</span><strong>'+change(e.amount,unit)+'</strong></summary><div class="finding-detail">'+(e.input?'<p class="small">'+input(e,'previous')+' → '+input(e,'current')+' · 변동 '+change(e.input.change,e.input.unit==='%'?'%p':e.input.unit)+(e.input.change_rate==null?'':' · '+change(e.input.change_rate,'%'))+'</p>':'')+(e.child_method?'<p class="small muted">'+esc(e.child_method)+'</p>':'')+(e.children?.length?factorTree(e.children,unit):'')+source(e.evidence_ids)+'</div></details>').join('')+'</div>';
 const waterfall=b=>{
   let value=b.previous;
   const bars=[{label:'전기',start:0,end:value,kind:'total',amount:value}];
   for(const e of b.effects){bars.push({label:e.label,start:value,end:value+e.amount,kind:e.amount<0?'down':'up',amount:e.amount});value+=e.amount}
   bars.push({label:'당기',start:0,end:b.current,kind:'total',amount:b.current});
   const vals=[0,...bars.flatMap(x=>[x.start,x.end])],min=Math.min(...vals),range=Math.max(...vals)-min||1,pos=x=>(x-min)/range*100;
   return '<div class="bridge-scroll"><div class="filing-bridge" role="group" aria-label="'+esc(b.label)+' 워터폴">'+bars.map(x=>'<div class="bridge-step"><span class="bridge-amount '+x.kind+'">'+(x.kind==='total'?money(x.amount,b.unit):change(x.amount,b.unit))+'</span><div class="bridge-track" aria-hidden="true"><i class="bridge-zero" style="bottom:'+pos(0)+'%"></i><i class="bridge-bar '+x.kind+'" style="bottom:'+pos(Math.min(x.start,x.end))+'%;height:'+Math.abs(x.end-x.start)/range*100+'%"></i></div><div class="bridge-label">'+esc(x.label)+'</div></div>').join('')+'</div></div>';
 };
 let blocks='';
 if(selected.length)blocks+=selected.map(b=>{
  const ranked=[...b.effects].sort((a,b)=>Math.abs(b.amount)-Math.abs(a.amount));
  const max=Math.max(1e-12,...ranked.map(e=>Math.abs(e.amount)));
  const rows=ranked.map(e=>[esc(e.label),input(e,'previous'),input(e,'current'),change(e.amount,b.unit),e.contribution==null?'—':num(e.contribution,1)+'%',
   '<span class="bridge-mini-track" style="display:block;width:100%;min-width:60px;height:6px;background:var(--line,transparent);border-radius:3px"><i style="display:block;height:100%;width:'+Math.min(100,Math.abs(e.amount)/max*100)+'%;background:'+(e.amount<0?'#b86b6b':'#3584e4')+';border-radius:3px"></i></span>']);
  const strongest=ranked.find(e=>!e.unexplained&&!e.label.includes('미설명')&&e.amount!==0);
  return '<details class="filing-finding"><summary><span class="finding-title">'+esc(b.label)+'</span><strong class="small">'+change(b.change,b.unit)+'</strong></summary><div class="finding-detail"><p class="small muted">'+money(b.previous,b.unit)+' → '+money(b.current,b.unit)+(b.change_rate!=null?' · '+change(b.change_rate,'%'):'')+' · '+esc(b.method)+'</p>'+(strongest?'<p><strong>최대 기여 요인: '+esc(strongest.label)+'</strong> '+change(strongest.amount,b.unit)+'</p>':'')+waterfall(b)+table(['변동 요인','전기 입력','당기 입력','기여액 / 폭','기여 비중','상대 규모'],rows,true)+(Math.abs(b.residual)>1e-8?'<p class="small muted">미설명 잔차 '+change(b.residual,b.unit)+'</p>':'')+'<details><summary>하위 요인 및 산출 근거</summary>'+factorTree(ranked,b.unit)+'</details>'+source(b.evidence_ids)+'</div></details>';
 }).join('');
 const history=(p.variance_history||[]).filter(b=>domains.includes(domain(b)));
 if(history.some(b=>history.filter(x=>x.label===b.label).length>1)){
  const labels=[...new Set(history.map(b=>b.label))];
  blocks+='<details class="filing-finding"><summary>기간별 기여도 변화</summary><div class="finding-detail">'+labels.map(label=>{
   const bs=history.filter(b=>b.label===label).sort((a,b)=>a.year-b.year);
   if(bs.length<2)return '';
   const names=[...new Set(bs.flatMap(b=>b.effects.map(e=>e.label)))];
   return '<h3>'+esc(label)+'</h3>'+table(['변동 요인',...bs.map(b=>b.year+'년')],names.map(n=>[esc(n),...bs.map(b=>change(b.effects.find(e=>e.label===n)?.amount, b.unit))]),true)+source(bs.flatMap(b=>b.evidence_ids));
  }).join('')+'</div></details>';
 }
 const prices=p.prices||[];
 if(business&&prices.length)blocks+='<div class="panel-body"><h3>판가와 원재료 가격 전년비</h3>'+table(['사업부문','판매가격','원재료 가격','스프레드'],prices.map(r=>[esc(r.branch),r.sale?((r.sale.approximate?'약 ':'')+change(r.sale.value,'%')):'미확인',r.input?((r.input.approximate?'약 ':'')+change(r.input.value,'%')):'미확인',change(r.spread,'%p')]),true)+'<p class="small muted">공시 부문 기준 상대 가격 변화이며, 실제 마진 변동폭이나 가격 전가율과 같지 않습니다.</p>'+source(prices.flatMap(r=>[...(r.sale?.evidence_ids||[]),...(r.input?.evidence_ids||[])]))+'</div>';
 const levels=p.price_levels||[];
 if(business&&levels.length){
  const years=[...new Set(levels.flatMap(r=>r.points.map(p=>p.year)))].sort((a,b)=>a-b);
  blocks+='<details class="filing-finding"><summary>제품·원재료 단가 추이 (공시 단위)</summary><div class="finding-detail">'+table(['품목 · 구분','단위',...years,'전년비'],levels.map(r=>[esc(r.label)+'<div class="small muted">'+esc(r.caption)+'</div>',esc(r.unit),...years.map(y=>{const v=r.points.find(p=>p.year===y)?.value;return v==null?'—':num(v,2)}),change(r.yoy,'%')]),true)+source(levels.flatMap(r=>r.points.flatMap(x=>x.evidence_ids)))+'</div></details>';
 }
 const metricKeys=financial?['revenue','cogs','sga','gross','operating_profit','operating_margin','cost_ratio','sga_ratio','pnl_da','performance_ebitda','performance_ebitda_margin','gpa','roe','roa','roic_proxy','leverage','ic_turnover','asset_turnover_perf','revenue_growth','cogs_growth','sga_growth','gross_growth','operating_profit_growth','incremental_roic_1','incremental_roic_3','incremental_roic_5']:risk?['cfo','cfi','cff','fcf','capex','ocf_capex_coverage','debt','net_debt','net_debt_ebitda_verified','debt_ocf','interest','interest_coverage','cum_fcf','debt_assets','cash_conversion']:production?['capex','capex_ratio','capex_ocf','capex_ebitda','capex_da','ppe','ppe_turnover','asset_turnover_perf','pnl_da','da_ratio','roic_proxy','capex_growth','ppe_growth','cum_capex','cip','cip_additions','cip_transfers']:[];
 const rows=(p.series||[]).filter(r=>metricKeys.includes(r.key));
 if(rows.length){
  const years=rows[0].points.map(x=>x.year);
  blocks+='<details class="filing-finding"><summary>동일 기준 연도별 상세 지표</summary><div class="finding-detail">'+table(['항목',...years],rows.map(r=>[esc(r.label),...r.points.map(x=>money(x.value,r.unit))]),true)+source(rows.flatMap(r=>r.points.flatMap(x=>x.evidence_ids)))+'</div></details>';
  const charts=financial?[['영업이익·EBITDA',['operating_profit','performance_ebitda'],'억원'],['비용률·영업이익률',['cost_ratio','sga_ratio','operating_margin'],'%']]:risk?[['현금흐름과 잉여현금',['cfo','cfi','cff','fcf'],'억원']]:production?[['설비투자 및 손익 반영 상각',['capex','pnl_da'],'억원']]:[];
  for(const [title,keys,u] of charts){
   const series=rows.filter(r=>keys.includes(r.key)).map(r=>({name:r.label,values:r.points.map(x=>x.value==null?null:x.value/(u==='억원'?1e8:1))}));
   if(series.length>1)blocks+='<div class="panel-body">'+chart(years,series,title,u)+'</div>';
  }
 }
 const adv=p.advanced||{};
 
 if(business&&adv.price_context?.length)blocks+='<details class="filing-finding"><summary>판가·원재료 가격 변화 교차 비교</summary><div class="finding-detail">'+adv.price_context.map(r=>'<h3>'+esc(r.branch)+'</h3>'+table(['연도','판가 전년비','원재료 전년비','스프레드','변동률 비'],r.points.map(x=>[x.year,change(x.sale,'%'),change(x.input,'%'),change(x.spread,'%p'),money(x.relative_ratio,'%')]),true)+'<p class="small muted">'+esc(r.limitation)+'</p>'+(r.lag_association?.length?table(['시차(년)','표본수','Pearson 상관'],r.lag_association.map(l=>[l.lag_years,l.n,num(l.correlation,3)]),true):'')+source(r.points.flatMap(x=>x.evidence_ids))).join('')+'</div></details>';
 if(production&&adv.investment_timeline?.length){
  const labels={capex:'현금 CAPEX',cip:'건설중인자산',cip_additions:'건설중인자산 취득',cip_transfers:'건설중인자산 대체',ppe:'유형자산',pnl_da:'손익 반영 상각',ppe_turnover:'유형자산회전율',cfo:'영업활동현금흐름',revenue:'매출',roic_proxy:'ROIC 대용',fcf:'FCF'};
  const units={ppe_turnover:'배',roic_proxy:'%'};
  blocks+='<details class="filing-finding"><summary>투자 집행 및 회수 관찰 타임라인</summary><div class="finding-detail">'+table(['공시연도','항목','금액 / 수치','전년 증감'],adv.investment_timeline.flatMap(r=>Object.entries(r.metrics).map(([k,v])=>[r.year,esc(labels[k]||k),money(v.value,units[k]||'원'),change(v.change,units[k]==='%'?'%p':units[k]||'원')])),true)+source(adv.investment_timeline.flatMap(r=>Object.values(r.metrics).flatMap(x=>x.evidence_ids)))+
  table(['공시연도','투자 대상','공시 구분','금액','투자 기간'],adv.investment_timeline.flatMap(r=>r.projects.map(x=>[r.year,esc(x.title),esc(x.basis),money(x.value,x.unit),esc(x.dates.map(d=>d.join(' ')).join(' · '))])),true)+source(adv.investment_timeline.flatMap(r=>r.projects.flatMap(x=>x.evidence_ids)))+'</div></details>';
 }
 if(production&&adv.operating_costs?.length)blocks+='<details class="filing-finding"><summary>설비 관련 비용 및 고정비 근거</summary><div class="finding-detail">'+table(['비용 항목','전기','당기','변동','검증 범위'],adv.operating_costs.map(r=>[esc(r.label),money(r.previous,'원'),money(r.current,'원'),change(r.change,'원'),esc(r.classification)]),true)+''+source(adv.operating_costs.flatMap(r=>r.evidence_ids))+'</div></details>';
 blocks+=performanceAssumptions(p,financial,risk);
 if(financial&&adv.wacc_inputs&&Object.keys(adv.wacc_inputs).length){
   const names={tax:'유효세율 대용',debt:'부채 장부가치',debtRate:'이자/평균부채 대용',equity:'시가총액',beta:'36개월 가격 베타',rf:'국고채 3년 월평균'};
   blocks+='<details class="filing-finding"><summary>WACC 자동 입력 근거</summary><div class="finding-detail">'+table(['항목','입력값','근거'],Object.entries(adv.wacc_inputs).map(([k,v])=>[esc(names[k]||k),num(v.value,2),esc(v.provider?(v.provider+' '+v.date):v.source?(v.source.name?v.source.name+' '+v.source.period+' · '+v.source.table+' / '+v.source.item:'KRX 월말 종합지수 및 종목 가격 '+v.source.months+'개월'):'공시 및 산식')]),true)+source(Object.values(adv.wacc_inputs).flatMap(x=>x.evidence_ids||[]))+'</div></details>';
 }

 if(production&&p.production_changes?.length)blocks+='<details class="filing-finding"><summary>생산·가동률 동기간 변화</summary><div class="finding-detail">'+table(['동일 분류','항목','전기','당기','증감','기준'],p.production_changes.map(r=>[esc(r.label),esc(r.metric),num(r.previous,2)+' '+esc(r.unit),num(r.current,2)+' '+esc(r.unit),change(r.change,r.unit==='%'?'%p':r.unit),esc(r.scope+' · '+r.basis)]),true)+source(p.production_changes.flatMap(r=>r.evidence_ids))+'</div></details>';
 if(!blocks&&p.bank&&!financial)return '';
 if(blocks&&p.gaps?.length)blocks+='<details class="filing-finding"><summary>근거·기준</summary><div class="finding-detail">'+p.gaps.map(compactAnalysisText).filter(Boolean).map(g=>'<p class="small muted">'+esc(g)+'</p>').join('')+'</div></details>';
 return blocks?panel('재무성과 요인분해 · 교차 검증','<p class="panel-body small muted">'+esc(p.scope||data.scope||'')+' · 기준일 '+esc(p.as_of||data.as_of||'')+'</p>'+blocks):'';
}

function filingCore(data, secondary=false) {
 const riskCount = data.findings.filter(row => row.tone === 'negative').length;
 const improvements = data.findings.filter(row => row.tone === 'positive').length;
 const checks = panel('주요 변화와 확인 사항', `<div class="panel-body filing-filters"><label>보기
  <select id="filing-finding-filter"><option value="all">전체 (${data.findings.length})</option><option value="negative">위험·부담 (${riskCount})</option><option value="positive">개선 (${improvements})</option></select></label></div>
  <div id="filing-findings">${filingFindings(data, 'all')}</div>`);
 const trend = panel('주요 지표 추이 비교', `<div class="panel-body">
  <label class="filing-trend-control">표시 기준<select id="filing-trend-mode"><option value="index">기준연도 = 100</option><option value="amount">금액 (억원)</option><option value="percent">비율 (%)</option></select></label>
  <div id="filing-trend-options">${filingTrendOptions(data, 'index')}</div>
 </div>`);
 const coverage = `<details class="panel filing-note"><summary><span class="finding-title">자료 범위와 추가 확인</span><span class="small muted">재무제표 계정 ${data.coverage.statements}개 · 주석 ${data.coverage.notes}개 · 추출 금액 열 ${data.coverage.tables}개</span></summary>
  <div class="panel-body">${[...data.gaps, ...data.checks, ...data.limits].map(compactAnalysisText).filter(Boolean).map(line => `<p class="small">${esc(line)}</p>`).join('')}</div>
 </details>`;
 const narrative = data.narratives.length ? panel('함께 확인할 공시 문장', data.narratives.slice(0, 5).map(note =>
  `<details class="filing-finding"><summary><span class="finding-title">${esc(note.title)}</span></summary><div class="finding-detail"><p>${esc(note.excerpt)}</p><p class="small muted">${esc(note.status)}</p>${sourceBtn(note.document_id)}</div></details>`).join('')) : '';
 const detail=performancePanel(data,['financial','risk','business','production']) + checks + trend + coverage;
 if(secondary)return uiDeferred('상세 요인분해·추이·공시 근거',detail);
 return filingScorecard(data)+deepPanel(data.deep_analysis,['financial','risk'],true,data)+detail+filingBridge(data)+narrative;
}

function filingEvidencePeriod(cell) {
 if (!cell.quarter) return cell.year + '년';
 if (cell.basis === 'ytd' && cell.quarter === 4) return cell.year + '년 연간';
 const basis = cell.basis === 'ytd' ? ' 누적' : cell.basis === 'instant' ? ' 말' : '';
 return cell.year + '년 ' + cell.quarter + '분기' + basis;
}

function filingEvidenceRows(ids, records=state.filing.evidence) {
 return ids.flatMap(id => {
  const evidence = records[id];
  return evidence ? (evidence.cells || [evidence]).map(cell => [evidence, cell]) : [];
 }).map(([evidence, cell]) => [
  esc(evidence.label), esc(filingEvidencePeriod(cell)),
  esc(cell.raw !== undefined ? cell.raw + (cell.raw.endsWith('%') && cell.original_unit === '%' ? '' : ' ' + cell.original_unit) : num(cell.value, 0) + '원'),
  `<span class="small">${esc(cell.note_title || cell.title || '')}<br>${esc(cell.locator)}${cell.method ? '<br>' + esc(cell.method) : ''}</span>`, esc(cell.receipt || '')+((cell.published_at||evidence.published_at)?'<div class="small muted">'+esc(String(cell.published_at||evidence.published_at).slice(0,10))+'</div>':''), sourceBtn(cell.document_id)
 ]);
}
function showFilingEvidence(id) {
 const evidence = state.filing?.evidence[id];
 if (evidence) showModal(evidence.label, table(['항목','기간','공시 수치·단위','원문 위치','접수번호','출처'], filingEvidenceRows([id]), true), null);
}

function showFilingProof(key) {
 const data = state.filing;
 const [type, id, year] = key.split(':');
 if (!data) return;
 let title, detail, ids;
 if (type === 'score') {
  const row = data.scorecard.find(item => item.metric === id);
  if (!row) return;
  title = row.label; detail = row.formula; ids = row.evidence_ids;
 } else if (type === 'finding') {
  const row = data.findings.find(item => item.id === id);
  if (!row) return;
  title = row.title; detail = row.fact; ids = row.evidence_ids;
 } else if (type === 'investment') {
  const row = data.investment.find(item => item.metric === id);
  const point = row?.points.find(item => item.year === Number(year));
  if (!point) return;
  title = year + '년 ' + row.label; detail = row.formula; ids = point.evidence_ids;
 } else {
  const bridge = data.profit_bridge;
  const effect = id === 'total' ? null : bridge.effects[Number(id)];
  title = effect?.label || '영업이익'; detail = bridge.description;
  ids = effect?.evidence_ids || bridge.total_evidence_ids;
 }
 showModal(title, (detail ? `<p>${esc(detail)}</p>` : '') +
  table(['항목','기간','공시 수치·단위','원문 위치','접수번호','출처'], filingEvidenceRows(ids), true), null);
}

function refreshFilingNotes(limit = notePageSize) {
 const matches = filingNoteMatches(state.filing, $('#filing-note-search').value.trim(), $('#filing-note-topic').value, $('#filing-note-order').value);
 $('#filing-note-results').innerHTML = filingNoteResults(matches, limit);
 if(typeof uiEvidenceSetup==='function')uiEvidenceSetup($('#main'));
 document.querySelectorAll('[data-note-topic]').forEach(b=>b.classList.toggle('selected',b.dataset.noteTopic===$('#filing-note-topic').value));
}

document.addEventListener('click', event => {
 const proof = event.target.closest('[data-filing-proof]');
 if (proof) showFilingProof(proof.dataset.filingProof);
 const detail = event.target.closest('[data-detail-ids]');
 if (detail) {
  const {detailIds, detailCompany, detailLabel} = detail.dataset;
  const records = detailCompany ? state.operatingComparison?.find(item => item.company.id === detailCompany)?.data.evidence : state.filing?.evidence;
  if (records) showModal(detailLabel, table(['항목','기간','공시 수치·단위','원문 위치','접수번호','출처'],
    filingEvidenceRows(detailIds.split(' '), records), true), null);
 }
 const topic=event.target.closest('[data-note-topic]');
 if(topic){$('#filing-note-topic').value=topic.dataset.noteTopic;refreshFilingNotes()}
 const more = event.target.closest('[data-note-more]');
 if (more) refreshFilingNotes(Number(more.dataset.noteMore));
});
document.addEventListener('input', event => {
 if (event.target.id === 'filing-note-search') refreshFilingNotes();
});
document.addEventListener('change', event => {
 const {id, value, dataset} = event.target;
 if (dataset.businessTrend) {
  const group = state.filing.business.find(item => item.key === dataset.businessTrend);
  $('#business-trend-' + group.key).innerHTML = businessTrend(group, value);
 }
 if (dataset.businessYear) {
  const group = state.filing.business.find(item => item.key === dataset.businessYear);
  $('#business-detail-' + group.key).innerHTML = businessYear(group, Number(value));
 }
 if (id === 'cash-detail-year') $('#cash-detail-period').innerHTML = filingCashDetail(state.filing, Number(value));
 if (id === 'compare-trend-metric') $('#compare-trend').innerHTML = comparisonTrend(state.comparison, value);
 if (id === 'operations-year') $('#operations-detail').innerHTML = operationYear(state.filing.operations.find(item => item.year === Number(value)));
 if (id === 'filing-note-topic' || id === 'filing-note-order') refreshFilingNotes();
 if(id==='filing-statement-kind')$('#filing-statement-rows').innerHTML=filingStatementRows(state.filing,value);
 if (id === 'filing-trend-mode') $('#filing-trend-options').innerHTML = filingTrendOptions(state.filing, value);
 if (id === 'filing-trend-base' || event.target.name === 'filing-trend-metric') {
  const keys = $$('input[name="filing-trend-metric"]:checked').map(input => input.value);
  $('#filing-trend').innerHTML = filingTrend(state.filing, $('#filing-trend-mode').value, keys, Number($('#filing-trend-base')?.value || 0));
 }
 if (id === 'filing-finding-filter') $('#filing-findings').innerHTML = filingFindings(state.filing, value);
});

function detailPoint(point, label, unit='억원', company='') {
 if (point?.value == null) return '<span class="muted">—</span>';
 const text = num(point.value / (unit === '억원' ? 1e8 : 1), 2) + (unit === '억원' ? '' : ' ' + unit);
 if (!point.evidence_ids?.length) return esc(text);
 return `<button class="textlink" data-detail-ids="${esc(point.evidence_ids.join(' '))}"
   data-detail-label="${esc(label)}" data-detail-company="${esc(company)}" aria-label="${esc(label + ' 공시 근거')}">${esc(text)}</button>`;
}

function annualDetailEmpty() {
 return panel('연간 공시 분석', '<p class="panel-body muted">연간 또는 4분기 누적·최근 12개월로 조회하면 사업구조와 현금·투자 주석을 비교할 수 있습니다.</p>');
}

function businessYear(group, year) {
 const point = group.years.find(item => item.year === year);
 if (!point?.rows.length) return `<p class="muted">${esc(point?.status || '해당 연도 자료 미확보')}</p>`;
 const bridge = group.bridges.find(item => item.year === year);
 const growth = new Map((bridge?.effects || []).map(item => [item.name, item]));
 const rows = point.rows.map(row => [
  esc(row.name), detailPoint(row.revenue, year + '년 ' + row.name + ' 매출'),
  (row.share ?? row.contribution_share) == null ? '—' : esc(num(row.share ?? row.contribution_share, 1) + '%'), detailPoint(row.profit, year + '년 ' + row.name + ' 영업손익'),
  row.margin == null ? '—' : esc(num(row.margin, 1) + '%'),
  detailPoint(growth.get(row.name), row.name + ' 매출 전년 대비 증감')
 ]);
 rows.push(['<strong>주석 합계</strong>', detailPoint(point.total, year + '년 매출액 합계 대조'),
            '—', detailPoint(point.profit_total, year + '년 영업이익 합계 대조'), '—', detailPoint(bridge && {value:bridge.change,evidence_ids:bridge.evidence_ids}, year + '년 전체 매출 증감')]);
 const alignment = bridge && !point.joined
  ? '전년 대비 증감은 같은 공시에 실린 비교표 기준입니다. 시계열에 표시한 분류와 다를 수 있습니다.'
  : bridge ? '전년 대비 증감은 같은 공시의 당기와 전기를 대조한 금액입니다.' : '같은 분류로 검증된 전기 공시 수치가 확보되면 증감액을 표시합니다.';
 return `<p class="small"><strong>${esc(point.basis)}</strong> · ${esc(point.status)}</p>` +
  table(['항목 (금액 억원)','매출액',point.rows.some(r=>r.contribution_share!=null)?'연결 매출 대비 (조정 포함)':'매출 비중','영업손익','영업이익률','전년 대비 매출 증감'], rows, true) +
  `<p class="small muted">${esc(alignment)}</p>`;
}

function annualPicker(id, label, years, selected, extra='') {
 return `<label class="filing-trend-control">${esc(label)}<select id="${esc(id)}" ${extra}>${years.map(year =>
  `<option value="${year}" ${year === selected ? 'selected' : ''}>${year}년</option>`).join('')}</select></label>`;
}

function businessTrend(group, key) {
 const years = group.years;
 const names = [...new Set(years.flatMap(item => item.rows.map(row => row.name)))].filter(name => name !== '내부거래 조정');
 const value = (row) => key === 'margin' ? row?.margin : row?.[key]?.value;
 const available = names.filter(name => years.some(item => value(item.rows.find(row => row.name === name)) != null));
 const unit = key === 'margin' ? '%' : '억원';
 const nameLinks = chartBusinessNameLinks(years);
 const lines = available.slice(0,6).map(name => ({name, referenceLinks: nameLinks.get(name)||[], breaks: years.map(item => !(key === 'revenue' ? item.joined : item.profit_joined)),
  values:years.map(item => {
   const amount = value(item.rows.find(row => row.name === name));
   return amount == null ? null : amount / (unit === '%' ? 1 : 1e8);
  })
 }));
 if (!lines.length) return '';
 return chart(years.map(item => item.year),lines,group.label + ' 추이',unit) +
  '<p class="small muted">확인된 수치를 연결합니다. 점선은 중간 기간 또는 비교 기준이 미확인되었거나 명칭이 유사한 분류 사이의 참고 연결입니다.' +
  (available.length > 6 ? ' 그래프에는 최대 6개 분류를 표시합니다. 표에서 전체 항목을 확인할 수 있습니다.' : '') + '</p>';
}

function filingBusiness(data,view='all') {
 if (!data.business) return annualDetailEmpty();
 const charts = data.business.map(group => {
  const years = group.years;
  const latest = years.findLast(item => item.rows.length) || years.at(-1);
  const lines = businessTrend(group, 'revenue');
  const chartPicker=years.some(item=>item.rows.some(row=>row.profit)) ?
   `<label class="filing-trend-control">그래프 지표<select data-business-trend="${esc(group.key)}"><option value="revenue">매출액</option><option value="profit">영업손익</option><option value="margin">영업이익률</option></select></label>` : '';
  return panel(group.label, `<div class="panel-body">
   ${chartPicker}<div id="business-trend-${esc(group.key)}">${lines}</div>
   <p class="small muted">${esc(years.map(item => item.year + '년 ' + (item.rows.length ? '공시 표 확인' : '미확보')).join(' · '))}</p>
   ${annualPicker('business-year-' + group.key, '표 기준연도', years.map(item => item.year), latest.year, 'data-business-year="' + group.key + '"')}
   <div id="business-detail-${esc(group.key)}">${businessYear(group, latest.year)}</div>
  </div>`);
 });
 return charts.join('') + performancePanel(data,['business']) + (view==='sales'?'':filingCommercial(data) + filingOperations(data) + revisionPanel(data));
}

function filingCashDetail(data, year) {
 const previous = data.cash_details.find(item => item.year === year - 1)?.metrics || {};
 const current = data.cash_details.find(item => item.year === year)?.metrics || {};
 const labels = {...data.financials.labels, ...data.cash_labels};
 const rows = keys => keys.map(key => {
  const label = labels[key];
  const old = previous[key], now = current[key];
  const unit = ['dso', 'dio', 'dpo', 'ccc'].includes(key) ? '일' : '억원';
  const delta = old && now ? signedValue(now.value - old.value, unit, unit === '억원' ? 1e8 : 1) : '—';
  return [esc(label), detailPoint(old, (year - 1) + '년 ' + label, unit), detailPoint(now, year + '년 ' + label, unit), esc(delta)];
 });
 const headers = ['항목 (금액 억원)', (year - 1) + '년', year + '년', '전년 대비'];
 return `<h3>영업현금흐름과 운전자본</h3>
  ${table(headers, rows(['cfo','wc_total','wc_receivables','wc_inventory','wc_payables','receivables','inventory','payables','dso','dio','dpo','ccc']), true)}
  <p class="small muted">현금효과는 현금흐름표와 주석의 표시 부호를 따릅니다. 양수는 현금흐름 증가, 음수는 감소입니다. 회전일수는 기초·기말 평균으로 계산하며 매입채무 회전일수는 매출원가를 사용합니다.</p>
  <details class="filing-trend-values"><summary>재고 구성 · 매출채권 연체와 충당금</summary>
   ${table(headers, rows(['inventory_raw','inventory_wip','inventory_goods','inventory_allowance','receivable_overdue','receivable_allowance']), true)}
   <p class="small muted">재고 평가손실 충당금은 기말 잔액입니다. 연체와 매출채권 손실충당금은 공시 연령표에 해당하는 범위입니다.</p>
  </details>
  <h3>투자 집행과 단기 상환 부담</h3>
  ${table(headers, rows(['capex','fcf','cip','cip_additions','cip_transfers','cash','debt_due_12m','debt_contract','short_debt','current_long_debt']), true)}
  <p class="small muted">건설중인자산의 취득·대체는 장부 변동입니다. 계약 현금흐름은 공시상 차입금 만기 구간의 금액이며 12개월 이내 만기 원금은 별도 항목입니다.</p>`;
}

function filingCash(data) {
 if (!data.cash_details) return annualDetailEmpty();
 return filingInvestment(data) + performancePanel(data,['risk']) + panel('연도별 현금 변동 근거', `<div class="panel-body">
   ${annualPicker('cash-detail-year', '상세 기준연도', data.cash_details.map(item => item.year), data.year)}
   <div id="cash-detail-period">${filingCashDetail(data, data.year)}</div>
 </div>`);
}

function filingOperations(data) {
 const rows = data.operations || [];
 const latest = rows.findLast(item => item.collected);
 if (!latest) return panel('생산·연구개발', '<p class="panel-body muted">분석 기간의 사업보고서에서 생산설비·연구개발 절이 확보되면 표시합니다. 감사보고서만 공개된 기업은 사업보고서 자료 범위가 다를 수 있습니다.</p>');
 const rd = Object.entries(data.rd_labels).map(([key, label]) => [esc(label), ...rows.map(item =>
  detailPoint(key==='rd_ratio'&&!item.rd_ratio_verified?null:item.rd[key], item.year + '년 ' + label, key === 'rd_ratio' ? '%' : '억원'))]);
 return panel('생산·연구개발', `<div class="panel-body">
  ${table(['연구개발 (금액 억원)', ...rows.map(item => item.year)], rd, true)}
  ${rows.some(item=>item.rd_status&&!item.rd_ratio_verified)?'<p class="small muted">동일한 재무제표 매출액과 대조되지 않은 연구개발비율은 표시하지 않습니다. 금액의 법인·집계 범위는 공시 근거를 확인하십시오.</p>':''}
  ${rows.some(item=>item.rd_ratio_scope&&item.rd_ratio_scope!==data.scope)?'<p class="small muted">일부 공시의 연구개발비율은 선택한 재무 범위와 기준이 다릅니다. 비교 화면에서는 해당 연도의 공시 기준을 표시합니다.</p>':''}
  ${annualPicker('operations-year','생산 공시 기준연도',rows.map(item => item.year),latest.year)}
  <div id="operations-detail">${operationYear(latest)}</div>
 </div>`);
}

function operationYear(item) {
 if (!item) return '';
 const sources = item.sources.map(sourceBtn).join(' ');
 return `<p class="small muted">${item.year}년 · 사업보고서 표시 기준. 생산량 기준 가동률과 시간 기준 가동률은 산식이 다릅니다.</p>` +
  table(['부문','품목','항목','측정 기준','수치'], item.production.map(row => [
   esc(row.branch), esc([row.product,row.site].filter(Boolean).join(' · ')), esc(row.metric), esc(row.basis), detailPoint(row, row.product + ' ' + row.metric, row.unit)
  ]), true) +
  `<p class="small">${sources || '해당 연도 사업보고서 절 미확보'}</p>`;
}

function compareOperatingSection(all) {
 if (!all.length) return '';
 const labels = ['연구개발비 총액 (억원)', '당기 비용 (억원)', '자산화 공시액 (억원)', '동일 매출 기준 연구개발비율'];
 const rows = all.map(({company, data}) => {
  const year = data.operations?.find(item => item.year === data.year);
  const point = (key, unit) => detailPoint(year?.rd[key], company.name + ' ' + data.rd_labels?.[key], unit, company.id);
  return [esc(company.name), point('rd_total','억원'), point('rd_expense','억원'), point('rd_capitalized','억원'),
   year?.rd_ratio_verified ? point('rd_ratio','%') : '<span class="muted">기준 미확인</span>'];
 });
 const output = all.flatMap(({company,data}) => (data.operations?.find(item => item.year === data.year)?.production || [])
  .map(row => [esc(company.name), esc(row.branch), esc([row.product,row.site].filter(Boolean).join(' · ')), esc(row.metric), esc(row.basis),
   detailPoint(row, company.name + ' ' + row.product, row.unit, company.id)]));
 const scope = all[0].data.scope === 'CFS' ? '연결' : '별도';
 return `<p class="small">${all[0].data.year}년 연간 · ${scope}</p>` + table(['기업', ...labels], rows, true) +
  '<p class="small muted">연구개발비율은 사업보고서의 총액과 선택 범위 재무제표의 매출액으로 공시 비율이 재현되는 경우에 표시합니다.</p>' +
  table(['기업','부문','품목','생산 지표','측정 기준','공시 수치'], output, true) +
  '<p class="small muted">생산 지표의 비교에는 품목·측정 단위·가동률 산식이 모두 일치하는지 확인해야 합니다.</p>';
}


function revisionPanel(data){
 const changes=data.revision_checks||[];
 if(!changes.length)return '';
 const point=cell=>`<strong>${num(cell.value/1e8,2)}</strong><br>${sourceBtn(cell.document_id)} <span class="small muted">${esc(cell.receipt)} · ${esc(cell.locator)}</span>`;
 return panel('공시값 변경 이력',`<div class="panel-body"><p class="small muted">공개 기준일까지 보존된 원문에서 같은 기간의 금액이 달라진 경우입니다.</p>`+
  table(['회계연도','항목 (억원)','변경 경로','이전 공시값','이후 공시값'],changes.map(item=>[
   esc(item.year),esc(item.label),esc(item.kind),point(item.before),point(item.after)
  ]),true)+'</div>');
}


function filingCommercial(data){
 const years=data.business_metrics || [];
 if(!years.length)return '';
 const mixtures=years.filter(entry=>entry.sales_mix);
 const projects=years.flatMap(entry=>entry.projects.map(item=>[entry.year,item]));
 const salesRows=mixtures.map(entry=>{
  const item=entry.sales_mix;
  return [esc(entry.year),detailPoint(item.exports,entry.year+'년 수출 매출'),detailPoint(item.domestic,entry.year+'년 내수 매출'),
   detailPoint(item.total,entry.year+'년 매출 합계 대조'),esc(num(item.share,2)+'%')];
 });
 const deals=projects.map(([year,item])=>[esc(year),esc(item.title),esc(projectLabels[item.metric]),esc(item.basis),
  esc(item.dates.map(([label,range])=>label+' '+range).join(' · ')),detailPoint(item,item.title+' '+projectLabels[item.metric],item.unit==='원'?'억원':item.unit)]);
 const views=(salesRows.length?'<h3>내수·수출</h3>'+table(['회계연도','수출(억원)','내수(억원)','매출 합계(억원)','수출 비중'],salesRows,true)+
  '<p class="small muted">기업이 사업보고서에 구분한 매출입니다. 선택한 범위의 재무제표 매출 합계와 대조한 기간을 표시합니다.</p>':'')+
  (deals.length?'<h3>수주·시설투자</h3>'+table(['공시연도','공시 항목','금액 유형','공시 기준','기간','금액'],deals,true)+
  '<p class="small muted">수주총액과 수주잔고는 별개입니다. 개별 시설투자액은 사업보고서 집계 기준입니다.</p>':'');
 return panel('판매 구조·주요계약·투자',`<div class="panel-body">${views||'<p class="small muted">선택 범위와 합계가 대조되는 내수·수출표 또는 금액과 단위가 표시된 수주·투자표를 확보하면 표시합니다.</p>'}</div>`);
}

// Evidence is grouped once per analysis case; each assertion references the
// numbered sources below instead of repeating source buttons on every line.
function deepPanel(data,domains=['financial'],refresh=false,analysis=null){
 if(data?.status==='unverified')return panel('심층 원인 분석',empty(esc(data.message||'심층 근거 미확인'),'','<button data-v2="retry">다시 확인</button>'));
 if(!data?.cases)return '';
 const stages=[['phenomenon','핵심 현상'],['direct_causes','직접 원인·설명'],['root_causes','근본 원인'],['relationships','인과관계'],['structural','구조적 판단'],['impacts','파급효과'],['prospects','향후 변수'],['gaps','상충 근거']];
 const confirmed=items=>(items||[]).filter(i=>['확인된 사실 및 원인','합리적 추론'].includes(i.classification)&&(i.sources||[]).length&&compactAnalysisText(i.text));
 const cases=domains.map(k=>data.cases[k]).filter(Boolean);if(!cases.length)return '';
 const cards=cases.map(c=>{
  const sources=new Map(),sourceKey=s=>s.document_id+'|'+s.locator;
  for(const [k] of stages)for(const item of confirmed(c[k]))for(const s of item.sources||[])if(!sources.has(sourceKey(s)))sources.set(sourceKey(s),{...s,index:sources.size+1});
  const blocks=stages.filter(([k])=>confirmed(c[k]).length).map(([k,label])=>'<section class="deep-stage"><h4>'+esc(label)+'</h4>'+confirmed(c[k]).map(item=>{
   const ids=(item.sources||[]).map(s=>sources.get(sourceKey(s))?.index).filter(Boolean);
   const tone=item.classification==='확인된 사실 및 원인'?'green':item.classification==='합리적 추론'?'amber':'';
   return '<div class="deep-claim">'+badge(item.classification,tone)+'<p>'+esc(compactAnalysisText(item.text))+(ids.length?' <small class="muted">['+ids.join(', ')+']</small>':'')+'</p></div>';
  }).join('')+'</section>').join('');
  const proof=sources.size?'<details class="deep-proof"><summary>근거 자료 · '+sources.size+'개 항목</summary>'+[...sources.values()].map(s=>'<article><strong>['+s.index+'] '+esc(s.title)+'</strong><small>공개 '+esc(s.published_on)+' · '+esc(s.locator)+'</small>'+sourceBtn(s.document_id)+'</article>').join('')+'</details>':'';
  const line=i=>{if(!compactAnalysisText(i.text))return '';const ids=(i.sources||[]).map(s=>sources.get(sourceKey(s))?.index).filter(Boolean);return '<p>'+(i.classification==='합리적 추론'?'<span class="small muted">추론 · </span>':'')+esc(compactAnalysisText(i.text))+(ids.length?' <small class="muted">['+ids.join(', ')+']</small>':'')+'</p>'};
  const isFinancial=c.domain==='financial';
  const raw=analysis?.profit_bridge;
  const b=isFinancial&&raw?.effects?.length&&Number.isFinite(raw.change)&&Number.isFinite(raw.previous)&&Number.isFinite(raw.current)&&Math.abs(raw.effects.reduce((a,e)=>a+e.amount,0)-raw.change)<=1?raw:null;
  const format=v=>num(v/1e8,2)+'억원';
  const signed=v=>(v>0?'+':'')+format(v);
  const lead=b?'<div class="deep-kpi"><span>영업이익 '+(b.change<0?'감소':b.change>0?'증가':'유지')+'</span><strong>'+esc(signed(b.change))+'</strong><small>'+esc(format(b.previous))+' → '+esc(format(b.current))+'</small></div>':
   (confirmed(c.phenomenon).length?line(confirmed(c.phenomenon)[0]):'');
  const effects=b?[...b.effects].sort((a,z)=>Math.abs(z.amount)-Math.abs(a.amount)):[];
  const scale=Math.max(1,...effects.map(e=>Math.abs(e.amount)));
  const rows=effects.map(e=>'<div class="deep-driver"><span>'+esc(e.label)+'</span><span class="deep-driver-track" aria-hidden="true"><i class="'+(e.amount<0?'adverse':'favorable')+'" style="width:'+Math.min(100,Math.abs(e.amount)/scale*100)+'%"></i></span><strong>'+esc(signed(e.amount))+'</strong></div>').join('');
  const margin=isFinancial?(analysis?.performance?.bridges||[]).find(x=>x.label==='영업이익률'&&x.reconciles&&Number.isFinite(x.change)&&x.effects?.length):null;
  const pp=v=>(v>0?'+':'')+num(v,2)+'%p';
  const marginText=margin?'<div class="deep-margin"><strong>영업이익률 '+esc(pp(margin.change))+'</strong><small>'+margin.effects.map(e=>esc(e.label)+' '+esc(pp(e.amount))).join(' · ')+'</small></div>':'';
  const quantified=b||margin?'<section class="deep-focus"><h4>변동 기여도</h4>'+rows+marginText+'<small class="muted">'+esc(b?.method||margin?.method||'')+' · 증감 합계 일치 · 회계적 기여분</small></section>':'';

  const priority=i=>(/경영진이 밝힌 원인|매출·손익구조 변동 주요원인/.test(i.text)?4:0)+(isFinancial&&/영업이익|영업손익|손익구조/.test(i.text)?2:0);
  const opLines=confirmed(c.direct_causes).filter(i=>!i.text.includes('회계적 기여분')).sort((a,z)=>priority(z)-priority(a));
  const unique=items=>[...new Map(items.map(i=>[compactAnalysisText(i.text),i])).values()];
  const causes=unique([...opLines,...confirmed(c.root_causes)]).slice(0,3);
  const root=causes.map(line).join('');
  const next=unique([...confirmed(c.impacts),...confirmed(c.prospects),...confirmed(c.structural)]).filter(i=>!isFinancial||/영업이익|영업손익|현금흐름|차입|수익성|원가율|판관비|설비투자/.test(i.text)).slice(0,2);
  const watch=next.map(line).join('');
  const refs=[...new Set([...(b?.total_evidence_ids||[]),...effects.flatMap(e=>e.evidence_ids||[]),...(margin?.evidence_ids||[])])].filter(id=>analysis?.evidence?.[id]);
  const numericProof=refs.length?'<details class="deep-proof"><summary>정량 근거 및 산식 · '+refs.length+'개</summary>'+table(['항목','기간','원문 수치','원문 위치','접수번호','출처'],filingEvidenceRows(refs,analysis.evidence),true)+'</details>':'';
  if(!lead&&!quantified&&!root&&!watch&&!blocks)return '';
  const highlights=(lead?'<section class="deep-focus deep-headline"><h4>핵심 변화</h4>'+lead+'</section>':'')+quantified;
  return '<article class="deep-case"><h3>'+esc(c.title)+'</h3>'+
    (highlights?'<div class="deep-result-overview '+(lead&&quantified?'deep-has-bridge':'')+'">'+highlights+'</div>':'')+
    (root?'<section class="deep-focus deep-cause-result"><h4>원인 및 근거</h4>'+root+'</section>':'')+
    (watch?'<section class="deep-focus"><h4>파급효과·회복 변수</h4>'+watch+'</section>':'')+numericProof+
    (blocks||proof?'<details class="deep-proof deep-details"><summary>세부 검증 결과 및 근거</summary><div class="deep-stages">'+blocks+'</div>'+proof+'</details>':'')+'</article>';
 }).join('');
 const timeline=(data.timeline||[]).length?'<details class="deep-proof"><summary>공시 사건·계약 변경 타임라인</summary><div class="ui-timeline">'+data.timeline.slice(-60).map(t=>'<article><time>'+esc(t.occurred_at||t.published_on)+'</time><div><small>공개 '+esc(t.published_on)+(t.occurred_at?' · 사건일 확인':' · 사건일 별도 미확인')+'</small><p>'+esc(t.text)+'</p>'+[...new Set((t.sources||[]).map(s=>s.document_id))].map(sourceBtn).join(' ')+'</div></article>').join('')+'</div></details>':'';
 const relevantPaths=(data.causal_paths||[]).filter(path=>cases.some(c=>(c.relationships||[]).some(r=>r.text.includes(path.nodes.join(' → ')))));
 const paths=relevantPaths.length?'<details class="deep-proof"><summary>복수 문서 원인 경로 · '+relevantPaths.length+'개</summary>'+relevantPaths.map(p=>'<article><strong>'+esc(p.nodes.join(' → '))+'</strong>'+p.steps.map((step,i)=>'<p><small>'+esc(i+1)+'. </small>'+esc(step.text)+' '+(step.sources||[]).map(s=>sourceBtn(s.document_id)).join(' ')+'</p>').join('')+'</article>').join('')+'</details>':'';
 const references=(data.supplemental_sources||[]);
 const additional=references.length?'<details class="deep-proof"><summary>추가 탐색 자료 · '+references.length+'건</summary>'+references.map(s=>'<article><strong>'+esc(s.title)+'</strong><small>'+esc(s.published_on)+' · '+esc(s.category)+' · '+esc(s.source_kind)+'</small><p>'+esc(s.summary||'')+'</p>'+sourceBtn(s.document_id)+'</article>').join('')+'</details>':'';
 const content=cards||paths||timeline?panel('심층 원인 분석','<div class="panel-body deep-analysis"><small class="muted">공개 기준일 '+esc(data.as_of)+' · '+(data.scope==='OFS'?'별도·공시 법인':'연결')+(data.year?' · '+esc(data.year)+'년':'')+'</small>'+cards+paths+timeline+additional+(refresh&&!state.demo&&data.discovery_needed?'<p data-deep-search-status class="small muted" role="status"></p>':'')+'</div>',refresh&&!state.demo?'<button data-v2="deep-refresh">자료 갱신</button>':''):'';
 return refresh&&!state.demo&&data.version===2&&data.discovery_needed?'<div data-deep-auto="'+esc(domains.join(','))+'" data-deep-year="'+esc(data.year)+'" data-deep-quarter="'+esc(data.quarter)+'" data-deep-scope="'+esc(data.scope)+'"'+(content?'':' hidden')+'>'+content+'</div>':content;
}
// The optional layer must not hold the page's loading overlay open. The
// ordinary financial/technology/production results render first.
function deepOptional(domains){
 return '<section class="panel deep-optional" data-deep-domains="'+esc(domains.join(','))+'"><div class="panel-header"><h2>심층 원인 분석</h2></div><p class="panel-body small muted" role="status">저장된 근거 분석 중</p></section>';
}
function deepHydrate(main,token){
 const slots=[...main.querySelectorAll('[data-deep-domains]')];if(!slots.length)return;
 const company=state.company,query=qs({start_year:filingStartYear(ctx().year)});
 const current=()=>token===renderId&&company===state.company&&query===qs({start_year:filingStartYear(ctx().year)});
 loadFilingAnalysis().then(data=>{
  if(!current())return;
  for(const slot of slots)if(main.contains(slot)){
   const domains=slot.dataset.deepDomains.split(',');
   const html=deepPanel(data.deep_analysis,domains,true,data)+performancePanel(data,domains);
   if(html){slot.outerHTML=html}else slot.remove();
  }
  if(typeof uiEvidenceSetup==='function')uiEvidenceSetup(main);
  deepAutoSources(main,token);
 }).catch(e=>{
  if(!current())return;
  for(const slot of slots)if(main.contains(slot))slot.innerHTML='<div class="panel-header"><h2>심층 원인 분석</h2></div>'+empty('심층 근거 확인 실패','기존 분석 자료는 유지됩니다.','<button data-v2="deep-refresh">관련 공시 추가 확인</button>');
 });
}

const deepSourceRuns=new Map();
function deepAutoSources(main,token){
 if(state.demo||typeof v2PrepareRequest!=='function')return;
 const context=v2Context(),generation=state.serverGeneration,key=JSON.stringify([generation,context]);
 const slots=[...main.querySelectorAll('[data-deep-auto]')].filter(el=>!el.dataset.deepStarted&&+el.dataset.deepYear===context.year&&+el.dataset.deepQuarter===(context.period==='annual'?4:context.quarter)&&el.dataset.deepScope===context.scope);
 if(!slots.length||!context.company_id)return;
 slots.forEach(el=>el.dataset.deepStarted='1');
 const current=()=>token===renderId&&key===JSON.stringify([state.serverGeneration,v2Context()]);
 const msg=(text)=>slots.forEach(slot=>{const p=slot.querySelector('[data-deep-search-status]');if(p&&main.contains(slot))p.textContent=text});
 let run=deepSourceRuns.get(key);
 if(!run||(!run.promise&&Date.now()-run.finished>6*60*60*1000)){
  if(deepSourceRuns.size>=40)deepSourceRuns.delete(deepSourceRuns.keys().next().value);
  run={finished:0,promise:null};deepSourceRuns.set(key,run);
  run.promise=v2PrepareRequest('deep-sources',context).then(result=>{run.result=result;return result}).catch(()=>{run.result={status:'failed'};return run.result}).finally(()=>{run.finished=Date.now();run.promise=null});
 }
 if(!run.promise){if(run.result?.status==='failed'||run.result?.status==='partial')msg('추가 탐색 일부 미확인 · 기존 자료 유지');return;}
 msg('추가 원문·연구자료 확인 중 · 기존 화면 사용 가능');
 run.promise.then(async result=>{
  if(!current())return;
  if(!result.detail?.collected){msg(result.status==='completed'?'추가 탐색 완료 · 새 자료 없음':'추가 탐색 일부 미확인 · 기존 자료 유지');return;}
  try{
   if(typeof uiInvalidate==='function')uiInvalidate();
   const data=await loadFilingAnalysis();if(!current())return;
   for(const slot of slots)if(main.contains(slot)){const body=deepPanel(data.deep_analysis,slot.dataset.deepAuto.split(','),true,data);if(body)slot.outerHTML=body}
   if(typeof uiEvidenceSetup==='function')uiEvidenceSetup(main);
  }catch(e){if(current())msg('추가 자료 갱신 미확인 · 기존 자료 유지')}
 }).catch(()=>{if(current())msg('추가 탐색 미완료 · 기존 자료 유지')});
}
