import {el, get, request} from './api.js';

const TIER_NAMES = {gold: '金级', silver: '银级', bulk: '批量'};
const REASON_NAMES = {
  unreachable: '无可达线路', latency: '超出时延预算', capacity: '剩余容量不足',
  fixed_latency: '固定路径超时延', fixed_capacity: '固定路径容量不足',
};

let getView = () => null;
let applySnapshotPlan = async () => {};
let lastResult = null;
let lastExpansion = null;
let runSeq = 0;

export function initExpansion({currentView, applySnapshotPlan: apply}) {
  getView = currentView;
  applySnapshotPlan = apply;
  get('expansion-open').addEventListener('click', openDialog);
  get('exp-example').addEventListener('click', loadExample);
  get('exp-run').addEventListener('click', () => { void runAnalysis(); });
}

function setStatus(text, error = false) {
  const node = get('exp-status');
  node.textContent = text;
  node.toggleAttribute('data-error', error);
}

function openDialog() {
  get('exp-error').textContent = '';
  if (!get('exp-text').value.trim()) get('exp-text').value = skeletonProposal();
  get('expansion').showModal();
}

function skeletonProposal() {
  const view = getView();
  const spans = view?.snapshot?.spans ?? [];
  const picked = spans.slice(0, 3);
  const candidates = picked.map((span, index) => ({
    span: span.id,
    label: `${span.source}→${span.target}`,
    tiers: [{id: `t${index + 1}`, capacity: Math.min(100000, Math.round(span.capacity * 1.5)), cost: 12000}],
  }));
  return JSON.stringify({
    name: '我的增容提案', budget: 60000, cost_unit: '成本点', candidates,
  }, null, 2);
}

async function loadExample() {
  const button = get('exp-example');
  button.disabled = true;
  get('exp-error').textContent = '';
  try {
    const lab = await request('expansion/example');
    get('exp-text').value = JSON.stringify(lab.expansion, null, 2);
    lastExpansion = lab.expansion;
    setStatus('已载入合成演练，正在把演练拓扑载入工作台…');
    await applySnapshotPlan(lab.snapshot, lab.plan);
    await runAnalysis();
  } catch (failure) {
    get('exp-error').textContent = failure.message;
    setStatus('样例载入失败', true);
  } finally {
    button.disabled = false;
  }
}

async function runAnalysis() {
  const view = getView();
  if (!view?.snapshot || !view?.plan) {
    get('exp-error').textContent = '工作台拓扑尚未载入，请稍后再试或先在「拓扑版本」打开拓扑。';
    return;
  }
  let expansion;
  try {
    expansion = JSON.parse(get('exp-text').value);
  } catch (failure) {
    get('exp-error').textContent = `提案 JSON 解析失败：${failure.message}`;
    return;
  }
  lastExpansion = expansion;
  get('exp-error').textContent = '';
  const button = get('exp-run');
  button.disabled = true;
  const seq = ++runSeq;
  setStatus('正在按原检修限额与需求排序，逐组合重跑…');
  try {
    const result = await request('expansion/analyze', {
      snapshot: view.snapshot, plan: view.plan, expansion,
    });
    if (seq !== runSeq) return;
    lastResult = result;
    renderResult(result);
    const truncated = result.counts.truncated ? '（组合数触及有界上限，结果可能不完整）' : '';
    setStatus(`选案完成：预算内评估 ${result.counts.evaluated} 组 · 金级阻断 ${result.baseline.gold_blocked_minutes} → ${result.best_gold_minutes} 分钟${truncated}`);
  } catch (failure) {
    if (seq === runSeq) {
      get('exp-error').textContent = failure.message;
      setStatus('选案失败', true);
    }
  } finally {
    button.disabled = false;
  }
}

/* ------------------------------ 渲染 ------------------------------ */

function renderResult(result) {
  const root = get('exp-result');
  root.replaceChildren();

  const kpis = el('div', undefined, 'exp-kpis');
  kpis.append(
    kpi('基线金级阻断', `${result.baseline.gold_blocked_minutes} 分钟`),
    kpi('最优金级阻断', `${result.best_gold_minutes} 分钟`, result.best_gold_minutes === 0 ? 'good' : ''),
    kpi('金级可压减', `${result.gold_improvement_minutes} 分钟`, result.gold_improvement_minutes > 0 ? 'good' : ''),
    kpi('总预算', `${result.budget} ${result.cost_unit}`),
    kpi('预算内评估', `${result.counts.evaluated} 组`),
  );
  root.append(kpis);

  if (result.counts.truncated) {
    root.append(el('p', `组合总数 ${result.counts.combos_total} 超过有界搜索上限 ${result.counts.evaluation_cap}，已按枚举顺序评估前 ${result.counts.evaluated} 个预算内组合；请减少档位或候选后重跑。`, 'exp-note'));
  }

  root.append(sectionTitle('推荐起点与同效权衡前沿'));
  root.append(recommendCard(result));
  const frontierRows = result.tradeoff_frontier.map((option, index) => [
    el('span', index === 0 ? '最低费用' : (index === result.tradeoff_frontier.length - 1 ? '零改道' : `权衡 ${index + 1}`), 'exp-pos'),
    selectionCell(option.selection),
    `${option.cost}`,
    `${option.gold_blocked_minutes}`,
    `${option.reroute_minutes}`,
    `${option.new_blocked_minutes}`,
    actionsCell(option),
  ]);
  root.append(tableNode(['定位', '升级选择（线路=档位）', `费用（${result.cost_unit}）`, '金级阻断(分)', '新增改道(分)', '连带阻断(分)', '值班操作'], frontierRows));

  root.append(sectionTitle('路径资格对照：延迟不合格的更宽路线'));
  root.append(tableNode(['需求', '等级', '速率/时延上限', '时延最短路径', '容量充足的最宽路径', '资格结论'],
    result.route_audit.map(a => [
      `${a.name}（${a.demand}）`,
      TIER_NAMES[a.tier] ?? a.tier,
      `${a.rate} / ${a.limit} ms`,
      pathCell(a.delay_shortest),
      pathCell(a.capacity_feasible),
      a.latency_ineligible_route
        ? badge(`延迟不合格 ${a.latency_ineligible_route.delay} > ${a.limit} ms（超 ${a.latency_ineligible_route.excess}）`, 'warn')
        : badge('时延合格', 'ok'),
    ])));

  const soloWrap = el('details', undefined, 'exp-details');
  const summary = el('summary', `单线独立增容收益（${result.solo_effects.length} 个档位；零收益也可能是联合提案必需件）`);
  const body = el('div', undefined, 'exp-details-body');
  const frontierTiers = new Set();
  for (const option of result.tradeoff_frontier) {
    for (const [span, tier] of Object.entries(option.selection)) frontierTiers.add(`${span}:${tier}`);
  }
  body.append(tableNode(['候选线路', '升级档', '容量(Mbps)', '费用', '单线金级阻断(分)', '单线收益(分)', '判读'],
    result.solo_effects.map(row => {
      const verdict = el('div', undefined, 'exp-chips');
      verdict.append(row.benefit_minutes === 0
        ? badge('单线零收益', 'muted')
        : badge(`减 ${row.benefit_minutes} 分`, 'ok'));
      if (frontierTiers.has(`${row.span}:${row.tier}`)) verdict.append(badge('同效前沿选用', 'info'));
      return [
        row.span_label,
        `${row.tier_label ?? row.tier}（${row.tier}）`,
        `${row.capacity}`,
        `${row.cost}`,
        `${row.gold_blocked_minutes}`,
        `${row.benefit_minutes}`,
        verdict,
      ];
    })));
  soloWrap.append(summary, body);
  root.append(soloWrap);

  root.append(sectionTitle('采购视角 · 价位跳变与候选搜索扩大'));
  root.append(renderJumps(result));

  const topWrap = el('details', undefined, 'exp-details');
  topWrap.append(el('summary', `全部方案按（金级阻断、费用、改道）排序的前 ${result.top_options.length} 项`));
  const topBody = el('div', undefined, 'exp-details-body');
  topBody.append(tableNode(['金级阻断', '费用', '新增改道', '连带阻断', '选择', '操作'],
    result.top_options.map(option => [
      `${option.gold_blocked_minutes}`, `${option.cost}`, `${option.reroute_minutes}`,
      `${option.new_blocked_minutes}`, selectionCell(option.selection), actionsCell(option),
    ])));
  topWrap.append(topBody);
  root.append(topWrap);

  const verifySlot = el('div');
  verifySlot.id = 'exp-verify-panel';
  root.append(verifySlot);
}

function recommendCard(result) {
  const option = result.recommended;
  const card = el('div', undefined, 'exp-rec');
  card.append(el('h3', `推荐起点 · ${option.key === 'baseline' ? '不增容即达最优' : '预算内费用最低的金级最优方案'}`));
  const chips = el('div', undefined, 'exp-chips');
  const entries = Object.entries(option.selection);
  if (!entries.length) chips.append(el('span', '不升级任何线路', 'exp-chip'));
  for (const [span, tier] of entries) {
    const candidate = lastExpansion?.candidates?.find(c => c.span === span);
    const tierRow = candidate?.tiers?.find(t => t.id === tier);
    chips.append(el('span', `${span} → ${tier}${tierRow ? `（${tierRow.capacity} Mbps）` : ''}`, 'exp-chip'));
  }
  card.append(chips);
  const metrics = el('div', undefined, 'exp-rec-metrics');
  metrics.append(
    metricText(`费用 <b>${option.cost}</b> ${result.cost_unit}`),
    metricText(`金级阻断 <b>${option.gold_blocked_minutes}</b> 分钟`),
    metricText(`新增改道 <b>${option.reroute_minutes}</b> 分钟`),
    metricText(`连带阻断 <b>${option.new_blocked_minutes}</b> 分钟（低等级）`),
  );
  card.append(metrics);
  const actions = el('div', undefined, 'exp-actions');
  actions.style.marginTop = '9px';
  const verifyButton = el('button', '值班复核所报收益', 'primary');
  verifyButton.type = 'button';
  verifyButton.addEventListener('click', () => { void verifyOption(option); });
  const viewButton = el('button', '在工作台时轴查看该方案');
  viewButton.type = 'button';
  viewButton.addEventListener('click', () => { void viewOption(option); });
  actions.append(verifyButton, viewButton);
  card.append(actions);
  return card;
}

function renderJumps(result) {
  const wrap = el('div');
  if (!result.price_jumps.length) {
    wrap.append(el('p', '相邻离散档之间没有检测到达到阈值（边际单价 ×1.8）的价位跳变或价格倒挂。'));
    return wrap;
  }
  const rows = result.price_jumps.map(w => {
    const verdict = w.recommend_expand_search
      ? badge('需要扩大候选搜索', 'warn')
      : w.latency_blocked_route ? badge('不建议 · 宽路时延不合格', 'muted') : badge('不改变金级最优', 'muted');
    const action = w.recommend_expand_search
      ? (() => {
          const box = el('span', undefined, 'exp-jump-action');
          const button = el('button', `加入 ${w.suggested_tier.capacity}Mbps 中间档并重跑`);
          button.type = 'button';
          button.addEventListener('click', () => addSuggestedTier(w));
          box.append(button);
          return box;
        })()
      : '—';
    return [
      `${w.span_label}（${w.span}）`,
      `${levelText(w.from_tier)} → ${levelText(w.to_tier)}`,
      w.jump_ratio == null ? '价格倒挂' : `×${w.jump_ratio}（边际 ${w.previous_marginal_unit ?? '—'} → ${w.marginal_unit}）`,
      verdict,
      w.reasons.join('；'),
      action,
    ];
  });
  wrap.append(tableNode(['候选线路', '价位跳变', '单价跳变', '采购结论', '依据', '扩搜操作'], rows));
  const summary = el('p', undefined);
  summary.style.cssText = 'color:var(--muted);font-size:12.5px;margin:8px 0 0';
  summary.textContent = result.search_expansion_required
    ? '存在需要扩大候选搜索的价位跳变：可让采购按建议容量补充中间档或引入替代线路后重跑。'
    : '现有跳变均不落在金级可行的容量瓶颈路径上，暂不需要为金级目标扩大搜索。';
  wrap.append(summary);
  return wrap;
}

async function addSuggestedTier(w) {
  let expansion;
  try {
    expansion = JSON.parse(get('exp-text').value);
  } catch (failure) {
    get('exp-error').textContent = `提案 JSON 解析失败：${failure.message}`;
    return;
  }
  const candidate = expansion.candidates?.find(c => c.span === w.span);
  if (!candidate) return;
  const id = `auto-${w.span}-${w.to_tier.id}`.replace(/[^a-zA-Z0-9_-]/g, '-').slice(0, 48);
  if (!candidate.tiers.some(tier => tier.id === id)) {
    candidate.tiers.push({
      id, capacity: w.suggested_tier.capacity, cost: w.suggested_tier.cost_hint,
      label: `采购建议中间档 ${w.suggested_tier.capacity} Mbps`,
    });
  }
  get('exp-text').value = JSON.stringify(expansion, null, 2);
  await runAnalysis();
}

async function verifyOption(option) {
  const slot = get('exp-verify-panel');
  slot.replaceChildren(el('p', '正在用同一套重放独立复算该方案…'));
  try {
    const verification = await request('expansion/verify', {
      snapshot: getView().snapshot, plan: getView().plan, expansion: lastExpansion,
      selection: option.selection,
      reported: {
        cost: option.cost,
        gold_blocked_minutes: option.gold_blocked_minutes,
        reroute_minutes: option.reroute_minutes,
      },
    });
    renderVerify(verification);
  } catch (failure) {
    slot.replaceChildren(el('p', `复核失败：${failure.message}`, 'error'));
  }
}

function renderVerify(v) {
  const slot = get('exp-verify-panel');
  slot.replaceChildren();
  const head = el('div', undefined, 'exp-verify-head');
  const matches = v.reported_check?.matches;
  head.append(el('strong', matches ? '✔ 值班复核：所报收益与独立重算一致' : '⚠ 复核发现上报值与重算不一致',
    matches ? 'exp-ok' : 'exp-bad'));
  head.append(el('span', `输入摘要 ${v.input_digest.slice(0, 16)} · 复算费用 ${v.cost} · 金级阻断 ${v.metrics.gold_blocked_minutes} 分钟 · 新增改道 ${v.metrics.reroute_minutes} 分钟`));
  slot.append(head);

  if (v.reported_check) {
    slot.append(tableNode(['核对项', '提案所报', '复核重算', '结果'],
      v.reported_check.checks.map(c => [c.field, `${c.reported}`, `${c.recomputed}`,
        c.match ? badge('一致', 'ok') : badge('不一致', 'warn')])));
  }

  const rows = [];
  for (const slice of v.slices) {
    for (const gold of slice.gold) {
      rows.push([`${slice.start}–${slice.end}`, `${gold.name}（${gold.demand}）`,
        ticketCell(gold.before), ticketCell(gold.after)]);
    }
  }
  slot.append(tableNode(['观察时段(分钟)', '金级需求', '复核前：原草案 + 不增容', '复核后：所选增容方案'], rows));
}

async function viewOption(option) {
  const view = getView();
  const capOf = new Map();
  for (const candidate of lastExpansion?.candidates ?? []) {
    for (const tier of candidate.tiers) capOf.set(`${candidate.span}:${tier.id}`, tier.capacity);
  }
  const upgraded = JSON.parse(JSON.stringify(view.snapshot));
  upgraded.name = `${view.snapshot.name}·增容方案`.slice(0, 72);
  for (const span of upgraded.spans) {
    const tierId = option.selection[span.id];
    if (tierId && capOf.has(`${span.id}:${tierId}`)) span.capacity = capOf.get(`${span.id}:${tierId}`);
  }
  await applySnapshotPlan(upgraded, view.plan);
  get('expansion').close();
}

/* ------------------------------ 小部件 ------------------------------ */

function kpi(label, value, modifier = '') {
  const node = el('div', undefined, 'exp-kpi');
  node.append(el('strong', value, modifier), el('span', label));
  return node;
}

function sectionTitle(text) {
  return el('h3', text, 'exp-section-title');
}

function metricText(html) {
  const node = el('span');
  node.innerHTML = html;
  return node;
}

function badge(text, kind = '') {
  return el('span', text, `exp-badge ${kind}`.trim());
}

function levelText(level) {
  if (!level?.id) return `${level.capacity} Mbps（不升级锚点）`;
  return `${level.id} ${level.capacity}Mbps@${level.cost}`;
}

function selectionCell(selection) {
  const box = el('div', undefined, 'exp-chips');
  const entries = Object.entries(selection);
  if (!entries.length) box.append(el('span', '不升级', 'exp-chip'));
  for (const [span, tier] of entries) box.append(el('span', `${span}=${tier}`, 'exp-chip'));
  return box;
}

function pathCell(view) {
  if (!view) return el('span', '无可达路径');
  const box = el('div');
  box.append(el('span', `${view.delay} ms`, 'mono'));
  box.append(document.createElement('br'));
  box.append(el('code', view.path.join(' → ')));
  return box;
}

function ticketCell(ticket) {
  const box = el('div', undefined, 'exp-ticket');
  box.append(el('span', ticket.status === 'routed' ? '已承载' : '阻断', `tag ${ticket.status}`));
  const path = ticket.path?.length ? ticket.path : (ticket.candidate?.length ? ticket.candidate : []);
  box.append(el('code', path.length ? path.join(' → ') : '无路径'));
  if (ticket.status === 'blocked') {
    const extras = [REASON_NAMES[ticket.reason] ?? ticket.reason,
      ticket.delay != null ? `${ticket.delay} ms` : null,
      ticket.limiters?.length ? `限额边 ${ticket.limiters.join('、')}` : null].filter(Boolean);
    box.append(el('small', extras.join(' · ')));
  } else {
    box.append(el('small', `端到端 ${ticket.delay} ms · 速率 ${ticket.rate} Mbps`));
  }
  return box;
}

function actionsCell(option) {
  const box = el('div', undefined, 'exp-actions');
  const verify = el('button', '复核收益');
  verify.type = 'button';
  verify.addEventListener('click', () => { void verifyOption(option); });
  const view = el('button', '时轴查看');
  view.type = 'button';
  view.addEventListener('click', () => { void viewOption(option); });
  box.append(verify, view);
  return box;
}

/** 支持单元格为字符串或 DOM 节点的表格构造（readout.table 只接受字符串）。 */
function tableNode(headers, rows) {
  const wrap = el('div', undefined, 'exp-table-wrap');
  const table = document.createElement('table');
  const head = table.createTHead().insertRow();
  for (const header of headers) head.append(el('th', header));
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const cell of row) {
      const td = document.createElement('td');
      if (cell instanceof Node) td.append(cell);
      else if (cell == null) td.textContent = '—';
      else td.textContent = String(cell);
      tr.append(td);
    }
  }
  wrap.append(table);
  return wrap;
}
