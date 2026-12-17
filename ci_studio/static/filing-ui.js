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
  <p class="small muted">같은 회계연도의 금액이 여러 공시에 있으면 최신 공시를 우선합니다. 표의 숫자를 누르면 사용한 공시를 확인할 수 있습니다.</p>
  ${missing ? '<p class="small muted">당기 유형·무형자산 취득액이 모두 확인될 때 CAPEX와 FCF를 표시합니다.</p>' : ''}
  ${table(['항목 (금액 억원)', ...categories], rows, true)}
 </div>`);
}

function filingFindings(data, filter) {
 const matches = data.findings.filter(finding => filter === 'all' || finding.tone === filter);
 if (!matches.length) return '<p class="panel-body muted">이 조건에 해당하는 확인 사항이 없습니다.</p>';
 return matches.map(finding => `<details class="filing-finding ${esc(finding.tone)}">
  <summary><span class="finding-title">${esc(finding.title)}</span><span class="finding-fact">${esc(finding.fact)}</span></summary>
  <div class="finding-detail"><p><b>해석</b> ${esc(finding.interpretation)}</p><p><b>추가 확인</b> ${esc(finding.follow_up)}</p>${filingProofButton('finding:' + finding.id)}</div>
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
 return panel('주석 찾기', `<div class="panel-body filing-filters">
  <label>검색<input id="filing-note-search" type="search" placeholder="차입금, 비용, 재고 등"></label>
  <label>분류<select id="filing-note-topic"><option value="all">전체 분류</option>${topics.map(topic => `<option value="${esc(topic)}">${esc(labels.get(topic) || '기타')}</option>`).join('')}</select></label>
  <label>정렬<select id="filing-note-order"><option value="change">금액 변동 큰 순</option><option value="filing">공시 추출 순</option></select></label>
 </div>`) + `<div id="filing-note-results">${filingNoteResults(filingNoteMatches(data, '', 'all', 'change'), notePageSize)}</div>`;
}

function filingStatements(data) {
 if (!data.statements.length) return panel('전체 재무제표', empty('전체 계정 원문 미수집', '재무·주석 수집 후 자동분석을 실행하십시오.'));
 return [['BS','재무상태표'],['IS','손익계산서'],['CIS','포괄손익계산서'],['CF','현금흐름표']].map(([key, label]) => {
  const rows = data.statements.filter(row => row.sj_div === key);
  if (!rows.length) return '';
  return panel(label, `<div class="panel-body small muted">공시의 당기·전기 표시 기준 · 금액 원</div>` +
   table(['계정','당기','전기','전전기','당기 누적','통화','근거'], rows.map(row => [
    esc(row.account_nm), esc(row.thstrm_amount || '미확인'), esc(row.frmtrm_amount || '미확인'),
    esc(row.bfefrmtrm_amount || '미확인'), esc(row.thstrm_add_amount || '—'), esc(row.currency), sourceBtn(row.document_id)
   ]), true));
 }).join('');
}

async function filingPage() {
 if (state.filingTab === 'review') return '<button data-action="filing-summary">← 자동분석 결과</button>' + await notesPage();
 const data = await api(`/api/filing-analysis/${state.company}?${qs()}`);
 state.filing = data;
 const active = state.filingTab || 'summary';
 const tabs = [['summary','핵심 분석'],['statements','재무제표'],['notes','주석 탐색'],['review','원문·추출 검토']];
 const controls = '<button class="primary" data-action="analyse-filings">재무·주석 수집 후 자동분석</button><button data-route="reports">보고서·내보내기</button>';
 const period = data.period === 'annual' ? '연간' : `${data.quarter}분기 · ${filingPeriods[data.period]}`;
 const html = heading(data.company + ' 공시 분석', `${data.year}년 ${period} · ${data.scope === 'CFS' ? '연결' : '별도'} · 공개 기준 ${data.as_of}`, controls) +
  `<nav class="analysis-tabs" aria-label="공시 분석 보기">${tabs.map(([id, label]) => `<button class="${id === active ? 'primary' : ''}" aria-pressed="${id === active}" data-action="filing-${id}">${label}</button>`).join('')}</nav>`;
 if (active === 'statements') return html + filingStatements(data);
 if (active === 'notes') return html + filingNotes(data);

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
  <div class="panel-body">${[...data.gaps, ...data.checks, ...data.limits].map(line => `<p class="small">${esc(line)}</p>`).join('')}</div>
 </details>`;
 const narrative = data.narratives.length ? panel('함께 확인할 공시 문장', data.narratives.slice(0, 5).map(note =>
  `<details class="filing-finding"><summary><span class="finding-title">${esc(note.title)}</span></summary><div class="finding-detail"><p>${esc(note.excerpt)}</p><p class="small muted">${esc(note.status)}</p>${sourceBtn(note.document_id)}</div></details>`).join('')) : '';
 return html + filingScorecard(data) + trend + filingBridge(data) + filingInvestment(data) + checks + narrative + coverage;
}

function filingEvidencePeriod(cell) {
 if (!cell.quarter) return cell.year + '년';
 if (cell.basis === 'ytd' && cell.quarter === 4) return cell.year + '년 연간';
 const basis = cell.basis === 'ytd' ? ' 누적' : cell.basis === 'instant' ? ' 말' : '';
 return cell.year + '년 ' + cell.quarter + '분기' + basis;
}

function filingEvidenceRows(ids) {
 return ids.flatMap(id => {
  const evidence = state.filing.evidence[id];
  return evidence ? (evidence.cells || [evidence]).map(cell => [evidence, cell]) : [];
 }).map(([evidence, cell]) => [
  esc(evidence.label), esc(filingEvidencePeriod(cell)),
  esc(cell.raw !== undefined ? cell.raw + ' ' + cell.original_unit : num(cell.value, 0) + '원'),
  `<span class="small">${esc(cell.note_title || cell.title || '')}<br>${esc(cell.locator)}${cell.method ? '<br>' + esc(cell.method) : ''}</span>`, esc(cell.receipt || ''), sourceBtn(cell.document_id)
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
}

document.addEventListener('click', event => {
 const proof = event.target.closest('[data-filing-proof]');
 if (proof) showFilingProof(proof.dataset.filingProof);
 const more = event.target.closest('[data-note-more]');
 if (more) refreshFilingNotes(Number(more.dataset.noteMore));
});
document.addEventListener('input', event => {
 if (event.target.id === 'filing-note-search') refreshFilingNotes();
});
document.addEventListener('change', event => {
 const {id, value} = event.target;
 if (id === 'filing-note-topic' || id === 'filing-note-order') refreshFilingNotes();
 if (id === 'filing-trend-mode') $('#filing-trend-options').innerHTML = filingTrendOptions(state.filing, value);
 if (id === 'filing-trend-base' || event.target.name === 'filing-trend-metric') {
  const keys = $$('input[name="filing-trend-metric"]:checked').map(input => input.value);
  $('#filing-trend').innerHTML = filingTrend(state.filing, $('#filing-trend-mode').value, keys, Number($('#filing-trend-base')?.value || 0));
 }
 if (id === 'filing-finding-filter') $('#filing-findings').innerHTML = filingFindings(state.filing, value);
});
