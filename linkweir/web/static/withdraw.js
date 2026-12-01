import {el, get, request} from './api.js';
import {table} from './readout.js';

const TIER = {gold: '金级', silver: '银级', bulk: '批量'};
const REASON = {
  unreachable: '无可达线路', latency: '超出时延预算', capacity: '剩余容量不足',
  fixed_latency: '固定路径超时延', fixed_capacity: '固定路径容量不足',
};

let dialog;
let errorBox;
let candidateBox;
let resultsBox;
let ctx = null;

function chip(text, className) {
  return el('span', text, `wd-chip ${className || ''}`);
}

function pathCode(path) {
  return el('code', (path && path.length) ? path.join(' → ') : '（无路径）', 'wd-path');
}

function linkTable(links) {
  const rows = Object.entries(links).map(([id, row]) => [id, `${row.used} / ${row.cap}`, row.orders.join('、') || '—']);
  const wrap = el('div', 'table-wrap');
  wrap.append(table(['有向线路', '占用 / 限额 (Mbps)', '在场作业'], rows));
  return wrap;
}

function ticketLine(ticket) {
  const row = el('div', undefined, 'wd-ticket-line');
  const head = el('div', undefined, 'wd-ticket-head');
  head.append(
    el('strong', ticket.id),
    chip(TIER[ticket.tier] || ticket.tier, `tier-${ticket.tier}`),
    chip(ticket.status === 'routed' ? '已承载' : '阻断', ticket.status),
    el('small', `${ticket.rate} Mbps${ticket.fixed ? ' · 固定' : ''}${ticket.delay == null ? '' : ` · ${ticket.delay} ms`}`),
  );
  row.append(head);
  if (ticket.status === 'routed') {
    row.append(pathCode(ticket.path));
    if (ticket.headroom != null) row.append(el('small', `获准时最小余量 ${ticket.headroom} Mbps`));
  } else {
    row.append(el('p', `${REASON[ticket.reason] || ticket.reason}${ticket.limiters && ticket.limiters.length ? ` · 限额线路 ${ticket.limiters.join('、')}` : ''}`));
    if (ticket.candidate && ticket.candidate.length) {
      const wrap = el('small', undefined, 'wd-candidate-line');
      wrap.append(document.createTextNode('候选 '), pathCode(ticket.candidate));
      row.append(wrap);
    }
  }
  return row;
}

function renderTrace(evaluation, container) {
  container.replaceChildren();
  const target = evaluation.target_after;
  const head = el('div', undefined, 'wd-trace-head');
  head.append(el('h4', `集合回查：撤回 ${evaluation.withdrawals.length ? evaluation.withdrawals.join('、') : '（空）'}`),
    chip(evaluation.restored ? '目标已恢复' : '目标仍阻断', evaluation.restored ? 'ok' : 'bad'));
  container.append(head);

  const before = evaluation.target_before;
  container.append(el('div', undefined, 'wd-verdict'),
    el('p', `试算前：${before.status === 'routed' ? '已承载' : '阻断'}${before.reason ? `（${REASON[before.reason] || before.reason}）` : ''} · ${before.path.length ? before.path.join(' → ') : '无获准路径'}`),
    el('p', `试算后：${target.status === 'routed' ? '已承载' : '阻断'}${target.reason ? `（${REASON[target.reason] || target.reason}）` : ''} · ${target.path.length ? target.path.join(' → ') : '无获准路径'}`));

  if (evaluation.interactions.length) {
    const box = el('div', undefined, 'wd-interactions');
    box.append(el('h5', '同段优先签发对照（含高等级重新选路）'));
    for (const note of evaluation.interactions) {
      const line = el('div', undefined, `wd-inter${note.rerouted ? ' reroute' : ''}${note.lost ? ' lost' : ''}`);
      const tags = [];
      if (note.restored) tags.push(chip('恢复', 'ok'));
      if (note.lost) tags.push(chip('转阻断', 'bad'));
      if (note.rerouted) tags.push(chip('改道', 'warn'));
      line.append(el('strong', note.id), ...tags,
        el('span', `${note.from_path.length ? note.from_path.join('→') : '—'}  ⇒  ${note.to_path.length ? note.to_path.join('→') : '—'}`));
      box.append(line);
    }
    container.append(box);
  }

  const tickets = el('div', undefined, 'wd-tickets');
  for (const ticket of evaluation.replay.tickets) tickets.append(ticketLine(ticket));
  container.append(el('h5', '当段逐票结果（按业务优先顺序）'), tickets);
  container.append(el('h5', '当段线路占用（占用 / 有效限额 Mbps · 在场作业）'),
    linkTable(evaluation.replay.links));
}

async function loadEvaluation(orderIds, traceContainer, button) {
  if (button) button.disabled = true;
  traceContainer.replaceChildren(el('p', '正在重放该集合…', 'wd-muted'));
  try {
    const response = await request('withdraw-evaluate', {
      snapshot_id: ctx.view.snapshot_id,
      plan: ctx.view.plan,
      segment_start: ctx.segmentStart,
      demand_id: ctx.ticketId,
      orders: orderIds,
    });
    renderTrace(response.evaluation, traceContainer);
  } catch (failure) {
    traceContainer.replaceChildren(el('p', failure.message, 'error'));
  } finally {
    if (button) button.disabled = false;
  }
}

function renderCandidates() {
  candidateBox.replaceChildren();
  const fieldset = el('fieldset', undefined, 'wd-candidates');
  fieldset.append(el('legend', '允许撤回的在场检修（勾选 = 本次试算允许撤回的作业）'));
  const grid = el('div', undefined, 'wd-candidate-grid');
  for (const order of ctx.activeOrders) {
    const label = el('label', undefined, 'wd-candidate');
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.checked = true;
    check.value = order.id;
    const info = el('span', undefined, 'wd-candidate-info');
    info.append(el('strong', order.name || order.id),
      el('small', `${order.id} · ${order.span} · 限额 ${order.cap} Mbps · [${order.start},${order.end})`));
    const badge = chip('待试算', 'pending');
    badge.dataset.role = 'badge';
    label.append(check, info, badge);
    grid.append(label);
  }
  fieldset.append(grid);
  const tools = el('div', undefined, 'wd-candidate-tools');
  const run = el('button', '运行撤单试算', 'primary');
  run.type = 'button';
  run.onclick = () => runTrial();
  const all = el('button', '全选', 'wd-mini');
  all.type = 'button';
  all.onclick = () => grid.querySelectorAll('input').forEach(i => { i.checked = true; });
  const relevantOnly = el('button', '只留通路相关', 'wd-mini');
  relevantOnly.type = 'button';
  relevantOnly.onclick = () => grid.querySelectorAll('.wd-candidate').forEach(labelNode => {
    const input = labelNode.querySelector('input');
    input.checked = labelNode.querySelector('[data-role=badge]')?.textContent !== '远离闭包·可剪枝';
  });
  const none = el('button', '全部取消', 'wd-mini');
  none.type = 'button';
  none.onclick = () => grid.querySelectorAll('input').forEach(i => { i.checked = false; });
  tools.append(all, relevantOnly, none, run);
  fieldset.append(tools);
  candidateBox.append(fieldset);
}

function annotateCandidateBadges(trial) {
  const byId = new Map(trial.present_orders.map(o => [o.id, o]));
  candidateBox.querySelectorAll('.wd-candidate').forEach(labelNode => {
    const id = labelNode.querySelector('input').value;
    const order = byId.get(id);
    const badge = labelNode.querySelector('[data-role=badge]');
    if (!order || !badge) return;
    badge.textContent = order.relevant
      ? `通路相关 · ${order.closure_demands.length} 个前置需求闭包`
      : '远离闭包 · 可剪枝';
    badge.className = `wd-chip ${order.relevant ? 'relevant' : 'distant'}`;
    labelNode.classList.toggle('distant', !order.relevant);
  });
}

function checkedOrderIds() {
  return [...candidateBox.querySelectorAll('.wd-candidate-grid input:checked')].map(i => i.value);
}

function distantOrdersTable(orders) {
  const wrap = el('div', 'table-wrap');
  wrap.append(table(['作业', '线路', '限额', '时间窗', '剪枝原因'],
    orders.map(o => [o.id, o.span, String(o.cap), `[${o.start},${o.end})`, o.reason || ''])));
  return wrap;
}

function renderReport(trial) {
  const prune = trial.pruning;
  resultsBox.replaceChildren();
  annotateCandidateBadges(trial);

  const target = trial.target;
  const cur = target.current;
  const head = el('div', undefined, 'wd-target');
  head.append(el('h3', `${target.name}（${target.id}）`),
    el('p', `${ctx.segmentLabel} · ${target.source} → ${target.target_site} · ${TIER[target.tier]} · ${target.rate} Mbps · 时延上限 ${target.limit} ms`));
  const curLine = el('p', undefined, 'wd-current');
  curLine.append(chip(cur.status === 'routed' ? '当段已承载' : '当段阻断', cur.status === 'routed' ? 'ok' : 'bad'),
    document.createTextNode(cur.status === 'routed'
      ? ` 当前路径 ${cur.path.join(' → ')}`
      : ` ${REASON[cur.reason] || cur.reason}${cur.limiters && cur.limiters.length ? `；限额线路 ${cur.limiters.join('、')}` : ''}；候选 ${(cur.candidate || []).join(' → ') || '—'}`));
  head.append(curLine);
  resultsBox.append(head);

  const metrics = el('div', undefined, 'wd-metrics');
  const kValue = trial.minimum === null ? '无解' : String(trial.minimum);
  for (const [label, value] of [
    ['最小撤回数', kValue],
    ['同最少集合', String(trial.sets.length)],
    ['在场候选', `${prune.candidate_total}（相关 ${prune.relevant_count} / 远离 ${prune.distant_count}）`],
    ['节省复跑', `${prune.saved_replays} 次`],
  ]) {
    const item = el('div', undefined, 'wd-metric');
    item.append(el('strong', value), el('span', label));
    metrics.append(item);
  }
  resultsBox.append(metrics);

  if (trial.minimum === null) {
    const box = el('div', undefined, 'wd-no-solution');
    box.textContent = '即使撤回全部允许候选，该需求在同段优先签发重放后仍未恢复（可能受固定路径或未放开约束影响）。';
    resultsBox.append(box);
  } else {
    const answer = el('p', undefined, 'wd-answer-line');
    answer.textContent = `最小撤回数为 ${trial.minimum}：以下 ${trial.sets.length} 个集合都能令 ${target.name} 在当段恢复；集合按草案作业原顺序枚举，每一套都用同一套优先签发（金→银→批量，同级按 ID）完整重放。`;
    resultsBox.append(answer);
  }

  const pruneBox = el('details', undefined, 'wd-prune');
  pruneBox.open = true;
  pruneBox.append(el('summary', '剪枝与复跑节省（时延闭包论证 + 全候选交叉核验）'));
  const pruneBody = el('div', undefined, 'wd-prune-body');
  pruneBody.append(el('p', prune.certificate));
  pruneBody.append(el('p', `朴素分层穷举需复跑 ${prune.naive_replays} 个当段方案（层 0 至 k=${trial.minimum ?? prune.relevant_count}，对全部 ${prune.candidate_total} 个允许候选）；闭包剪枝后实际复跑 ${prune.performed_replays} 次，省去 ${prune.saved_replays} 次。`));
  if (trial.certification) {
    const cert = trial.certification;
    pruneBody.append(el('p', cert.match ? 'wd-cert ok' : 'wd-cert bad'),
      `交叉核验（${cert.method}）：${cert.full_replays} 次全候选复跑，最小集合与剪枝结果${cert.match ? '完全一致' : '不一致'}`);
  }
  pruneBody.append(el('p', '闭包覆盖线路（目标与全部前置需求的时延可行路径并集）：'), pathCode(prune.closure_spans));
  if (prune.distant_orders.length) {
    pruneBody.append(el('h5', `被剪枝的 ${prune.distant_orders.length} 个远离作业（对应子集复跑全部省去）`));
    pruneBody.append(distantOrdersTable(prune.distant_orders));
  } else {
    pruneBody.append(el('p', '本次允许清单中没有闭包外作业，未发生结构剪枝。'));
  }
  pruneBox.append(pruneBody);
  resultsBox.append(pruneBox);

  if (trial.sets.length) {
    const setsBox = el('section', undefined, 'wd-sets');
    setsBox.append(el('h3', '全部同样少的撤回集合（点击「逐集合回查」核对完整重放）'));
    const detail = el('div', undefined, 'wd-detail');
    detail.id = 'wd-detail';
    trial.sets.forEach((set, i) => {
      const card = el('div', undefined, `wd-set-card${i === 0 ? ' active' : ''}`);
      const top = el('div', undefined, 'wd-set-top');
      top.append(el('strong', `集合 ${i + 1} · 撤回 ${set.size} 项`));
      const chips = el('div', undefined, 'wd-order-chips');
      for (const oid of set.orders) chips.append(chip(oid, 'order'));
      top.append(chips);
      card.append(top);
      const tgt = set.target;
      card.append(el('p', 'wd-set-result'),
        document.createTextNode(`目标恢复 → ${tgt.path.join(' → ')}（${tgt.delay} ms · 最小余量 ${tgt.headroom ?? '—'} Mbps）`));
      const reroutes = set.interactions.filter(n => n.rerouted || n.lost || n.restored);
      if (reroutes.length) {
        const eff = el('div', undefined, 'wd-set-effects');
        for (const n of reroutes) {
          eff.append(el('span', undefined, `wd-effect-tag ${n.lost ? 'bad' : n.restored ? 'ok' : 'warn'}`),
            document.createTextNode(`${n.id} ${(n.from_path || []).join('→') || '—'}⇒${(n.to_path || []).join('→') || '—'}`));
        }
        card.append(eff);
      }
      const actions = el('div', undefined, 'wd-set-actions');
      const traceBtn = el('button', '逐集合回查', 'primary wd-mini');
      traceBtn.type = 'button';
      traceBtn.onclick = () => {
        document.querySelectorAll('.wd-set-card').forEach(c => c.classList.remove('active'));
        card.classList.add('active');
        loadEvaluation(set.orders, detail, traceBtn);
        if (typeof detail.scrollIntoView === 'function') {
          detail.scrollIntoView({behavior: 'smooth', block: 'nearest'});
        }
      };
      const applyBtn = el('button', '按此集合撤单并全窗重演', 'wd-mini');
      applyBtn.type = 'button';
      applyBtn.onclick = () => { if (ctx.onApplySet) ctx.onApplySet(set.orders); };
      actions.append(traceBtn, applyBtn);
      card.append(actions);
      setsBox.append(card);
    });
    setsBox.append(detail);
    resultsBox.append(setsBox);
    loadEvaluation(trial.sets[0].orders, detail, null);
  }

  const traps = trial.singleton_probes.filter(p => p.reroute_trap);
  const probeBox = el('section', undefined, 'wd-probes');
  probeBox.append(el('h3', '单动作探针与改道陷阱'));
  if (traps.length) {
    const warn = el('div', undefined, 'wd-trap-banner');
    warn.append(el('strong', `发现 ${traps.length} 个单撤回陷阱：`),
      document.createTextNode('撤回看似解除瓶颈的作业，可能释放早到的高等级需求改道、挤占目标通路，目标仍阻断。所有集合必须按完整优先重放判定，不能只核对目标当前路径。'));
    probeBox.append(warn);
  }
  const probeDetail = el('div', undefined, 'wd-detail');
  const probeRows = trial.singleton_probes.map(p => {
    const btn = el('button', '回查', 'wd-mini');
    btn.type = 'button';
    btn.onclick = () => loadEvaluation(p.orders, probeDetail, btn);
    const effectText = p.high_priority_effects
      .map(e => `${e.id}:${(e.from_path || []).join('→') || '—'}⇒${(e.to_path || []).join('→') || '—'}`)
      .join('；') || '—';
    return [p.orders.join('、') || '（空）',
      p.restored ? '恢复' : `仍阻断${p.target.limiters && p.target.limiters.length ? `（${p.target.limiters.join('、')}）` : ''}`,
      p.reroute_trap ? '是' : '否', effectText, btn];
  });
  probeBox.append(table(['单项撤回', '目标结果', '改道陷阱', '高等级对照', ''], probeRows));
  probeBox.append(probeDetail);
  const singletonOk = trial.singleton_probes.filter(p => p.restored);
  if (singletonOk.length && trial.minimum > 1) {
    probeBox.append(el('p', `有 ${singletonOk.length} 个单项探针可恢复目标，但最小层 k=${trial.minimum} 的枚举以分层结果为准；请以「全部同样少的集合」为准。`, 'wd-muted'));
  }
  resultsBox.append(probeBox);
}

async function runTrial() {
  if (!ctx) return;
  const orderIds = checkedOrderIds();
  if (!orderIds.length) {
    errorBox.textContent = '至少保留一个允许撤回的在场作业；不撤回任何作业时可直接在工作台查看当段现状。';
    return;
  }
  errorBox.textContent = '';
  resultsBox.setAttribute('aria-busy', 'true');
  resultsBox.replaceChildren(el('p', '正在按优先签发语义分层逐集合重放…', 'wd-muted'));
  try {
    const result = await request('withdraw-trial', {
      snapshot_id: ctx.view.snapshot_id,
      plan: ctx.view.plan,
      segment_start: ctx.segmentStart,
      demand_id: ctx.ticketId,
      order_ids: orderIds,
    });
    renderReport(result.trial);
  } catch (failure) {
    resultsBox.replaceChildren();
    errorBox.textContent = failure.message;
    resultsBox.append(el('p', failure.message, 'error'));
  } finally {
    resultsBox.removeAttribute('aria-busy');
  }
}

export function openWithdraw(context) {
  dialog = get('withdraw');
  errorBox = get('withdraw-error');
  candidateBox = get('withdraw-candidates');
  resultsBox = get('withdraw-results');
  ctx = context;
  errorBox.textContent = '';
  renderCandidates();
  resultsBox.replaceChildren(el('p', '正在读取当段在场检修并试算…', 'wd-muted'));
  dialog.showModal();
  runTrial();
}
