import {el, get, request} from './api.js';
import {table} from './readout.js';

const kind = {continuous: '连续阻断', total: '全组总量'};
const span = row => `${row.start}–${row.end}`;
const scope = rows => rows.map(span).join('、') || '—';

function evidence(rows) {
  return rows.map(row => {
    const covered = row.reviewed ? `，复查内 ${row.reviewed.map(span).join('、') || '未覆盖'}` : '';
    return `${row.demand ? `${row.demand} ` : ''}${span(row)}`
      + (row.reviews?.length ? `（${row.reviews.join('、')}）` : '') + covered;
  }).join('；') || '—';
}

export function verdictTable(verdict) {
  const rows = [];
  for (const group of verdict.groups) {
    for (const violation of group.violations) {
      rows.push([group.name, kind[violation.kind], violation.demand ?? '全组',
        `${violation.value} / ${violation.limit} 分钟`, evidence(violation.evidence)]);
    }
    if (!group.violations.length) {
      rows.push([group.name, '未越界', '—', `${group.counted} / ${group.total} 分钟`, '与另一组共用同一次重放']);
    }
  }
  return table(['值班组', '门槛', '业务', '实测 / 限额', '时间证据'], rows);
}

export function verdictHead(verdict) {
  return el('p', verdict.approved ? '两个值班组均通过。' : '批准前存在同时违反的门槛。',
    verdict.approved ? 'approval-pass' : 'approval-fail');
}

export function verdictScope(verdict) {
  return el('p', `复查并集 ${scope(verdict.reviewed)} · ${verdict.reviewed_minutes} 分钟`
    + ` · 本次新增 ${verdict.added_minutes} 分钟 · 沿用 ${verdict.carried_minutes} 分钟`);
}

export function drawApproval(record) {
  get('approval-record').textContent = record?.id ? `判定 ${record.id.slice(0, 12)}` : '未封存';
  const target = get('approval');
  if (!record) {
    target.replaceChildren(el('p', '尚无额度判定。'));
    return;
  }
  target.replaceChildren(verdictHead(record.verdict), verdictTable(record.verdict),
    verdictScope(record.verdict));
}

export function showApproval(current, policy, reviews, actions) {
  const dialog = get('approval-dialog');
  const error = get('approval-error');
  const preview = get('approval-preview');
  const seal = get('approval-seal');
  let proposed;
  get('quota-text').value = JSON.stringify(policy, null, 2);
  get('review-text').value = JSON.stringify(reviews, null, 2);
  error.textContent = '';
  preview.replaceChildren();
  seal.disabled = true;
  dialog.showModal();
  const read = () => ({
    snapshot_id: current().snapshot_id, plan: current().plan,
    policy: JSON.parse(get('quota-text').value), reviews: JSON.parse(get('review-text').value),
  });
  get('approval-form').onsubmit = async event => {
    event.preventDefault();
    const button = event.submitter;
    button.disabled = true;
    error.textContent = '';
    try {
      proposed = read();
      const result = await request('assess', proposed);
      preview.replaceChildren(verdictHead(result.verdict), verdictTable(result.verdict),
        verdictScope(result.verdict), el('p', '确认无误后封存判定。'));
      seal.disabled = false;
    } catch (failure) {
      seal.disabled = true;
      error.textContent = failure.message;
    } finally { button.disabled = false; }
  };
  seal.onclick = async () => {
    seal.disabled = true;
    error.textContent = '';
    try {
      await actions(proposed);
      dialog.close();
    } catch (failure) {
      error.textContent = failure.message;
    } finally { seal.disabled = false; }
  };
}

export function showReviews(record, append) {
  const dialog = get('review-dialog');
  const error = get('review-error');
  const list = get('review-list');
  const result = get('review-result');
  error.textContent = '';
  result.replaceChildren();
  const paint = state => {
    list.replaceChildren(table(['复查', '窗口', '状态'],
      state.reviews.map(row => [row.id, span(row), '已并入并集'])),
    el('p', `复用重放 ${state.replay_id.slice(0, 12)} · 复查并集 ${scope(state.verdict.reviewed)}`));
  };
  paint(record);
  get('follow-text').value = JSON.stringify([{id: 'follow', window: {start: 0, end: 120}}], null, 2);
  dialog.showModal();
  get('review-form').onsubmit = async event => {
    event.preventDefault();
    const button = event.submitter;
    button.disabled = true;
    error.textContent = '';
    try {
      const next = await append(JSON.parse(get('follow-text').value));
      paint(next);
      drawApproval(next);
      result.replaceChildren(el('p', `追加复查 ${next.id.slice(0, 12)} · 新增 ${next.verdict.added_minutes} 分钟`
        + ` · 沿用 ${next.verdict.carried_minutes} 分钟 · ${next.verdict.approved ? '两组通过' : '存在违反'}`));
    } catch (failure) {
      error.textContent = failure.message;
    } finally { button.disabled = false; }
  };
}
