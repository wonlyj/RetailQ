const $ = id => document.getElementById(id);
const PAGE = 20;
const metricKeys = ['recall@1', 'recall@3', 'recall@5', 'recall@10', 'mrr', 'faithfulness'];
const metricLabel = { 'recall@1': 'Recall@1', 'recall@3': 'Recall@3', 'recall@5': 'Recall@5',
  'recall@10': 'Recall@10', mrr: 'MRR@10', faithfulness: 'Faithfulness' };
const sourceLabel = { retrieval_low_conf: '检索证据不足', self_check: '生成自评不足', user_feedback: '用户点踩' };
const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2, minimumFractionDigits: 2 });
const date = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
let offset = 0;
let activePanel = 'reviews';
let requests = 0;
let detailRequests = 0;
let selectedId = null;
let decisionPending = false;
let runs = [];
let metric = 'recall@10';

const element = (tag, value = null, className = '') => {
  const node = document.createElement(tag);
  if (value !== null) node.textContent = value;
  if (className) node.className = className;
  return node;
};
const score = value => Number.isFinite(value) ? number.format(value * 100) + '%' : '—';
const when = value => {
  const parsed = new Date(value);
  return Number.isFinite(parsed.getTime()) ? date.format(parsed) : '—';
};
function status(id, message, isError = false) {
  $(id).textContent = message;
  $(id).classList.toggle('error', isError);
}
async function api(path, body) {
  const response = await fetch('/api/flywheel' + path, body ? {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-RetailQ-Console': '1' },
    body: JSON.stringify(body),
  } : { cache: 'no-store' });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error?.message || '请求未成功，请稍后重试。');
  return data;
}
async function loadPanel() {
  const sequence = ++requests;
  status('pageStatus', '加载中…');
  try {
    if (activePanel === 'reviews') {
      const data = await api(`/reviews?status=${$('status').value}&offset=${offset}&limit=${PAGE}`);
      if (sequence !== requests) return;
      if (!data.items.length && offset > 0) {
        offset = Math.max(0, offset - PAGE);
        return loadPanel();
      }
      renderReviews(data);
    } else {
      const data = await api('/evaluations?limit=30');
      if (sequence !== requests) return;
      runs = data.runs;
      renderEvaluations();
    }
    status('pageStatus', '');
  } catch (error) {
    if (sequence === requests) status('pageStatus', error.message, true);
  }
}
function renderReviews(data) {
  const rows = data.items.map(item => {
    const row = element('tr');
    const question = element('button', item.normalized_question, 'link-button');
    question.type = 'button';
    question.addEventListener('click', () => void openDetail(item.id));
    const first = element('td');
    first.append(question);
    row.append(first, element('td', item.occurrence_count),
               element('td', item.ai_suggested_answer || '—'), element('td', item.review_status));
    return row;
  });
  $('reviewRows').replaceChildren(...rows);
  $('total').textContent = data.total + ' 项';
  $('emptyReviews').hidden = data.items.length > 0;
  $('previous').disabled = offset === 0;
  $('next').disabled = offset + PAGE >= data.total;
}
function renderSource(source) {
  const details = element('details');
  details.append(element('summary', source.raw_question),
                 element('span', (sourceLabel[source.source] || source.source) + ' · ' + when(source.created_at), 'source-meta'));
  const evidence = source.retrieved_chunks;
  const chunks = Array.isArray(evidence) ? evidence : evidence?.chunks || [];
  if (evidence === null) {
    details.append(element('p', '本轮没有检索。', 'quiet'));
  } else if (Array.isArray(evidence) && !evidence.length) {
    details.append(element('p', '本轮已检索，未召回候选。', 'quiet'));
  } else if (!Array.isArray(evidence)) {
    details.append(element('p', chunks.length ? '已回捞可用片段，历史快照不完整。' : '这条历史证据无法恢复。', 'quiet'));
  }
  for (const piece of chunks) {
    const block = element('div', null, 'chunk');
    const rank = Number.isFinite(piece.score) ? '相似度 ' + piece.score.toFixed(4) : '分数未保留';
    block.append(element('strong', piece.question || '召回片段'),
                 element('div', [rank, piece.source].filter(Boolean).join(' · '), 'source-meta'),
                 element('p', piece.text, 'copy'));
    details.append(block);
  }
  return details;
}
function showDetail(item) {
  $('detailTitle').textContent = item.normalized_question;
  const publishing = item.publication_state === 'failed' ? ' · 发布未完成，可重试' : item.publication_state === 'pending' ? ' · 等待发布核查' : '';
  $('detailStatus').textContent = item.review_status + ' · ' + item.occurrence_count + ' 次' + publishing;
  $('draft').textContent = item.ai_suggested_answer || '暂无示例答案。';
  $('sources').replaceChildren(...item.sources.map(renderSource));
  $('decisionForm').hidden = item.review_status !== '待审';
  $('answer').value = item.pending_approval?.approved_answer ?? item.ai_suggested_answer ?? '';
  $('category').value = item.pending_approval?.category || '';
  $('answer').readOnly = $('category').readOnly = Boolean(item.pending_approval);
  $('reject').disabled = Boolean(item.pending_approval);
  $('approve').textContent = item.pending_approval ? '重试发布' : '通过并发布';
  status('decisionStatus', item.review_status === '通过' ? '已发布到知识库' + (item.chunk_id ? ' · 知识块 ' + item.chunk_id : '') : '');
}
async function openDetail(id) {
  const sequence = ++detailRequests;
  selectedId = id;
  $('detailTitle').textContent = '加载详情…';
  $('detailStatus').textContent = '';
  $('draft').textContent = '';
  $('sources').replaceChildren();
  $('decisionForm').hidden = true;
  status('decisionStatus', '');
  if (!$('detail').open) $('detail').showModal();
  try {
    const item = await api('/reviews/' + id);
    if (sequence === detailRequests && $('detail').open) showDetail(item);
  } catch (error) {
    if (sequence === detailRequests) status('decisionStatus', error.message, true);
  }
}
async function decide(decision) {
  if (!selectedId || decisionPending) return;
  const body = { decision };
  if (decision === 'approve') {
    body.approved_answer = $('answer').value.trim();
    body.category = $('category').value.trim();
    if (!body.approved_answer || !body.category) {
      status('decisionStatus', '请填写核准答案与知识分类。', true);
      return;
    }
  }
  const id = selectedId;
  decisionPending = true;
  $('approve').disabled = $('reject').disabled = true;
  status('decisionStatus', decision === 'approve' ? '正在发布并核对有效索引…' : '正在保存审核结果…');
  try {
    showDetail(await api(`/reviews/${id}/decision`, body));
    void loadPanel();
  } catch (error) {
    try {
      const result = await api('/reviews/' + id);
      if (result.pending_approval || result.review_status !== '待审') showDetail(result);
    } catch { /* Keep the last known detail and the original failure. */ }
    status('decisionStatus', error.message, true);
  } finally {
    decisionPending = false;
    $('approve').disabled = false;
    $('reject').disabled = $('answer').readOnly;
  }
}
function valueFor(run, key) {
  return key.startsWith('recall@') ? run.metrics.recall[key.split('@')[1]] : run.metrics[key];
}
function delta(change) {
  if (!Number.isFinite(change)) return element('span', '—', 'delta');
  if (Math.abs(change) < 1e-8) return element('span', '持平', 'delta');
  const direction = change < 0 ? '下降 ' : '上升 ';
  return element('span', direction + number.format(Math.abs(change) * 100) + ' 个百分点',
                 change < 0 ? 'delta down' : 'delta');
}
function renderEvaluations() {
  const latest = runs.at(-1);
  $('emptyEvaluations').hidden = Boolean(latest);
  $('metrics').replaceChildren(...metricKeys.map(key => {
    const button = element('button', null, 'metric');
    button.type = 'button';
    button.setAttribute('aria-pressed', String(metric === key));
    button.append(element('span', metricLabel[key]), element('strong', latest ? score(valueFor(latest, key)) : '—'),
                  delta(latest?.changes?.[key]));
    button.addEventListener('click', () => { metric = key; renderEvaluations(); });
    return button;
  }));
  $('evaluationRows').replaceChildren(...runs.map(run => {
    const row = element('tr');
    const stamp = element('td', when(run.created_at));
    if (run.corpus_changed) stamp.append(element('span', '语料已更新', 'delta'));
    if (!run.comparable_to_prior && run !== runs[0]) stamp.append(element('span', '评估口径变化', 'delta'));
    const cases = element('td', run.dataset_size);
    cases.append(element('span', `作答 ${run.metrics.answered} · 拒答 ${run.metrics.refused}`, 'delta'));
    row.append(stamp, element('td', run.triggered_by), cases);
    for (const key of metricKeys) {
      const cell = element('td', score(valueFor(run, key)));
      const denominator = key === 'faithfulness' ? run.metrics.denominators.faithfulness : run.metrics.denominators.retrieval;
      cell.append(delta(run.changes[key]), element('span', '计分题数 ' + denominator, 'delta'));
      row.append(cell);
    }
    return row;
  }));
  $('chartTitle').textContent = metricLabel[metric] + ' 趋势';
  drawChart();
}
function drawChart() {
  if ($('evaluations').hidden) return;
  const canvas = $('chart');
  const { width, height } = canvas.getBoundingClientRect();
  const device = window.devicePixelRatio || 1;
  canvas.width = Math.floor(width * device);
  canvas.height = Math.floor(height * device);
  const context = canvas.getContext('2d');
  context.scale(device, device);
  const left = 42, right = Math.max(left + 1, width - 16), top = 13, bottom = height - 24;
  context.font = '12px sans-serif';
  context.fillStyle = '#506b61';
  context.strokeStyle = '#dce7e1';
  for (const mark of [0, .25, .5, .75, 1]) {
    const y = bottom - mark * (bottom - top);
    context.beginPath(); context.moveTo(left, y); context.lineTo(right, y); context.stroke();
    context.fillText(Math.round(mark * 100) + '%', 3, y + 4);
  }
  const timestamps = runs.map(run => Date.parse(run.created_at));
  if (runs.length) {
    context.textAlign = 'left';
    context.fillText(when(runs[0].created_at), left, height - 5);
    if (runs.length > 1) {
      context.textAlign = 'right';
      context.fillText(when(runs.at(-1).created_at), right, height - 5);
    }
  }
  const span = Math.max(1, timestamps.at(-1) - timestamps[0]);
  let last = null;
  runs.forEach((run, index) => {
    const value = valueFor(run, metric);
    if (!Number.isFinite(value)) { last = null; return; }
    const position = timestamps[index] === timestamps[0] && span === 1
      ? index / Math.max(1, runs.length - 1) : (timestamps[index] - timestamps[0]) / span;
    const x = left + position * (right - left), y = bottom - value * (bottom - top);
    if (last && run.comparable_to_prior) {
      context.strokeStyle = value < last.value ? '#a43839' : '#086c5e';
      context.beginPath(); context.moveTo(last.x, last.y); context.lineTo(x, y); context.stroke();
    }
    context.fillStyle = '#086c5e';
    context.beginPath(); context.arc(x, y, 3.4, 0, Math.PI * 2); context.fill();
    last = { x, y, value };
  });
}
function selectPanel() {
  activePanel = location.hash === '#evaluations' ? 'evaluations' : 'reviews';
  for (const panel of ['reviews', 'evaluations']) {
    $(panel).hidden = panel !== activePanel;
    $(panel + '-tab').setAttribute('aria-current', panel === activePanel ? 'page' : 'false');
  }
  void loadPanel();
}

$('reload').addEventListener('click', () => void loadPanel());
$('status').addEventListener('change', () => { offset = 0; void loadPanel(); });
$('previous').addEventListener('click', () => { offset = Math.max(0, offset - PAGE); void loadPanel(); });
$('next').addEventListener('click', () => { offset += PAGE; void loadPanel(); });
$('closeDetail').addEventListener('click', () => { if (!decisionPending) $('detail').close(); });
$('detail').addEventListener('cancel', event => { if (decisionPending) event.preventDefault(); });
$('reject').addEventListener('click', () => void decide('reject'));
$('decisionForm').addEventListener('submit', event => { event.preventDefault(); void decide('approve'); });
window.addEventListener('hashchange', selectPanel);
new ResizeObserver(drawChart).observe($('chart'));
selectPanel();
