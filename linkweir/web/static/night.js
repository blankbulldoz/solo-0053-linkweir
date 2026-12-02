import {el, get, request} from './api.js';

let report = null;
let doc = null;
let objective = 'earliest_finish';
let accountingPlan = 'burst-few-windows-full-rate';

function status(text, error = false) {
  const node = get('status');
  node.textContent = text;
  node.dataset.error = String(error);
}

function pct(minute) {
  const t = doc.transfer;
  return ((minute - t.earliest_start) / (t.latest_finish - t.earliest_start)) * 100;
}

function pctWidth(start, end) {
  return pct(end) - pct(start);
}

function metric(label, value) {
  const box = el('div', null, 'plan-metric');
  box.append(el('span', label), el('strong', String(value)));
  return box;
}

function renderChips() {
  const t = doc.transfer;
  const chips = get('chips');
  chips.replaceChildren();
  const items = [
    ['传输总量', `${t.volume_mb.toLocaleString()} MB`],
    ['最早开跑', `${t.earliest_start} 分钟`],
    ['最后完成', `≤ ${t.latest_finish} 分钟`],
    ['允许速率档', `${t.rate_tiers.join(' / ')} Mbps`],
    ['最长暂停', `${t.max_pause_minutes} 分钟`],
    ['时延预算', `${t.delay_limit_ms} ms`],
    ['源 → 宿', `${t.source} → ${t.target}`],
  ];
  for (const [label, value] of items) {
    const chip = el('span', null, 'chip');
    chip.append(el('b', `${label}：`), document.createTextNode(value));
    chips.append(chip);
  }
  get('scenario-name').textContent = doc.name;
  get('ruleset').textContent = report.ruleset;
}

function renderAnswer() {
  const box = get('answer');
  const rec = report.recommendation[objective];
  if (!rec) {
    box.hidden = true;
    return;
  }
  const plan = report.plans.burst.id === rec.plan_id ? report.plans.burst : report.plans.spread;
  box.hidden = false;
  box.replaceChildren();
  const badge = el('span', rec.label, 'badge');
  const body = el('div');
  body.append(el('h2', `${rec.label}：${rec.plan_id}`));
  body.append(el('p', rec.summary));
  const metrics = el('div', 'answer-metrics');
  const m = plan.metrics;
  for (const [label, value] of [
    ['完成时刻', `${m.completion_min} min`],
    ['连接段数', `${m.run_count}（重开 ${m.reopen_count}）`],
    ['活跃分钟', `${m.active_minutes} min`],
    ['交付量', `${Math.round(m.delivered_mb).toLocaleString()} MB`],
  ]) {
    const cell = el('div');
    cell.append(el('strong', value), document.createTextNode(label));
    metrics.append(cell);
  }
  box.append(badge, body, metrics);
  document.querySelectorAll('[data-objective]').forEach(btn =>
    btn.setAttribute('aria-pressed', String(btn.dataset.objective === objective)));
  renderCompare();
}

function renderTrack(plan) {
  const wrap = el('div', 'track-wrap');
  const track = el('div', 'track');
  for (const order of doc.online_plan.orders) {
    const band = el('div', 'maint');
    band.style.left = `${pct(order.start)}%`;
    band.style.width = `${pctWidth(order.start, order.end)}%`;
    band.title = `维护 ${order.id}：${order.span} [${order.start},${order.end}) 限额 ${order.cap}`;
    track.append(band);
  }
  for (const run of plan.runs) {
    const bar = el('div', `run t${run.tier} ${run.role === 'backup' ? 'backup' : ''}`);
    bar.style.left = `${pct(run.start)}%`;
    bar.style.width = `${Math.max(pctWidth(run.start, run.end), 0.6)}%`;
    bar.textContent = `${run.tier}`;
    bar.title = `#${run.seq} ${run.start}–${run.end} ${run.tier}Mbps ${run.route_id}：${run.path.join('→')}`;
    track.append(bar);
  }
  const ticks = el('div', 'axis-ticks');
  const t = doc.transfer;
  const points = new Set([t.earliest_start, t.latest_finish]);
  for (let x = Math.ceil(t.earliest_start / 30) * 30; x < t.latest_finish; x += 30) points.add(x);
  for (const minute of [...points].sort((a, b) => a - b)) {
    const tick = el('span', String(minute));
    tick.style.left = `${pct(minute)}%`;
    ticks.append(tick);
  }
  wrap.append(track, ticks);
  return wrap;
}

function renderRunTable(plan) {
  const wrap = el('div', 'run-table');
  const table = el('table');
  table.innerHTML = '<thead><tr><th>#</th><th>区间(分)</th><th>速率</th><th>时长</th><th>交付(单位)</th><th>路线</th><th>时延</th></tr></thead>';
  const tbody = el('tbody');
  for (const run of plan.runs) {
    const tr = el('tr');
    for (const value of [
      run.seq, `${run.start}–${run.end}`, `${run.tier} Mbps`, `${run.duration_min} min`,
      run.units, `${run.role} · ${run.route_id}`, `${run.delay_ms} ms`,
    ]) tr.append(el('td', String(value)));
    tr.children[5].textContent = `${run.route_id}（${run.path.join('→')}）`;
    tbody.append(tr);
  }
  table.append(tbody);
  wrap.append(table);
  return wrap;
}

function renderPlanCard(plan, key) {
  const recPlanId = report.recommendation[objective]?.plan_id;
  const card = el('section', `panel plan-card ${recPlanId === plan.id ? 'recommended' : ''}`);
  const head = el('div', 'panel-head');
  const title = el('div');
  title.append(el('h2', key === 'burst' ? 'A · 少数时段跑满（满档优先）' : 'B · 更多分钟低速传输（最少连接）'));
  title.append(el('p', plan.note || '由事件网格 DP 在暂停上限、时延预算与逐段余量约束下求出。'));
  title.append(el('p', `ID：${plan.id} · 目标：${plan.objective}`));
  head.append(title);
  card.append(head);
  const m = plan.metrics;
  const metrics = el('div', 'plan-metrics');
  for (const [label, value] of [
    ['完成(分钟)', m.completion_min],
    ['连接段', m.run_count],
    ['活跃分钟', m.active_minutes],
    ['最大暂停', `${m.max_pause_observed}′`],
  ]) metrics.append(metric(label, value));
  card.append(metrics, renderTrack(plan), renderRunTable(plan));
  if (plan.validation.ok) {
    card.append(el('p', 'pass-note', '✓ 容量 / 端到端时延 / 暂停上限 / 时限 / 总量复核全部通过'));
  } else {
    const note = el('p', 'fail-note');
    note.textContent = `✗ 复核未通过：${plan.validation.violations.length} 项`;
    card.append(note);
  }
  return card;
}

function renderCompare() {
  const box = get('compare');
  box.replaceChildren();
  if (report.plans.burst) box.append(renderPlanCard(report.plans.burst, 'burst'));
  if (report.plans.spread) box.append(renderPlanCard(report.plans.spread, 'spread'));
}

function renderRoutes() {
  const wrap = get('routes-table');
  const table = el('table');
  table.innerHTML = '<thead><tr><th>路线</th><th>角色/来源</th><th>有向路径</th><th>端到端时延</th><th>各速率档可行窗口(分钟)</th></tr></thead>';
  const tbody = el('tbody');
  for (const route of report.routes) {
    const tr = el('tr');
    tr.append(el('td', route.id));
    tr.append(el('td', `${route.role} / ${route.source_kind}`));
    tr.append(el('td', route.path.join(' → ')));
    const delayTd = el('td');
    delayTd.append(el('span', route.delay_ok ? 'route-ok' : 'route-bad',
      `${route.delay_ms} / ${route.delay_limit_ms} ms ${route.delay_ok ? '✓' : '✗ 超限'}`));
    tr.append(delayTd);
    const winTd = el('td');
    for (const [tier, windows] of Object.entries(route.tier_windows)) {
      const text = windows.length ? windows.map(w => `[${w[0]},${w[1]})`).join(' ') : '无可行窗口';
      winTd.append(el('div', null, `tier-${tier}`), document.createTextNode(`${tier} Mbps：${text}`));
    }
    tr.append(winTd);
    tbody.append(tr);
  }
  table.append(tbody);
  wrap.replaceChildren(table);
}

function renderRejected() {
  const box = get('rejected');
  box.replaceChildren();
  for (const plan of report.rejected_candidates) {
    const card = el('div', 'rejected-card');
    const head = el('div', 'panel-head');
    head.append(el('h3', `✗ ${plan.id} · ${plan.style}`));
    const body = el('div', 'body');
    if (plan.note) body.append(el('p', null, plan.note));
    for (const v of plan.validation.violations) {
      const item = el('div', 'violation');
      item.append(el('code', v.code), document.createTextNode(`：${v.message}`));
      if (v.code === 'pause_exceeded') {
        item.append(el('div', null, `暂停区间 [${v.from_end}, ${v.to_start}) = ${v.pause_minutes} 分钟，上限 ${v.limit_minutes} 分钟`));
      }
      if (v.code === 'route_latency' && v.worst_segment) {
        item.append(el('div', null, `最慢段 ${v.worst_segment.span} 单段 ${v.worst_segment.delay_ms}ms；全程累计 ${v.delay_ms}ms > 预算 ${v.limit_ms}ms`));
      }
      body.append(item);
    }
    card.append(head, body);
    box.append(card);
  }
}

function renderOnline() {
  const box = get('online-slices');
  box.replaceChildren();
  for (const slice of report.online_view.slices) {
    const row = el('div', 'online-slice');
    row.append(el('div', 'time', `[${slice.start}, ${slice.end})`));
    const detail = el('div');
    const bits = slice.tickets.map(ticket => {
      const label = `${ticket.id}(${ticket.status}${ticket.reason ? `/${ticket.reason}` : ''})`;
      const span = el('span', null, ticket.status === 'blocked' ? 'blocked' : '');
      span.textContent = label;
      return span;
    });
    bits.forEach((bit, index) => {
      if (index) detail.append(document.createTextNode(' · '));
      detail.append(bit);
    });
    row.append(detail);
    box.append(row);
  }
}

function renderAccountingSelect() {
  const select = get('accounting-select');
  select.replaceChildren();
  if (!report.accounting.link_slices[accountingPlan]) {
    accountingPlan = report.plans.burst?.id || Object.keys(report.accounting.link_slices)[0];
  }
  for (const planId of Object.keys(report.accounting.link_slices)) {
    const btn = el('button', planId);
    btn.type = 'button';
    btn.setAttribute('aria-pressed', String(planId === accountingPlan));
    btn.onclick = () => { accountingPlan = planId; renderAccounting(); };
    select.append(btn);
  }
}

function renderLinkTable() {
  const rows = report.accounting.link_slices[accountingPlan] || [];
  const wrap = get('link-table');
  const table = el('table');
  table.innerHTML = '<thead><tr><th>切片</th><th>线路</th><th>限额</th><th>在线占用</th><th>维护</th><th>夜班峰值</th><th>夜班分钟</th><th>夜班单位</th><th>合计峰值</th><th>夜班后余量</th></tr></thead>';
  const tbody = el('tbody');
  for (const row of rows) {
    const tr = el('tr');
    for (const value of [
      `[${row.slice_start},${row.slice_end})`, row.span, row.cap_mbps, row.online_used_mbps,
      row.maintenance_orders.join(',') || '—', row.night_peak_mbps, row.night_minutes,
      row.night_units, row.combined_peak_mbps, row.headroom_after_night_mbps,
    ]) tr.append(el('td', String(value)));
    if (row.headroom_after_night_mbps < 0) tr.style.color = '#963a2c';
    tbody.append(tr);
  }
  table.append(tbody);
  wrap.replaceChildren(table);
}

function renderLedger() {
  const wrap = get('ledger-table');
  const table = el('table');
  table.innerHTML = '<thead><tr><th>方案</th><th>#</th><th>区间</th><th>速率</th><th>时长</th><th>单位</th><th>MB</th><th>路线</th></tr></thead>';
  const tbody = el('tbody');
  for (const row of report.accounting.run_ledger) {
    const tr = el('tr');
    for (const value of [
      row.plan_id, row.seq, `${row.start}–${row.end}`, `${row.tier} Mbps`,
      `${row.duration_min} min`, row.units, row.mb, `${row.route_id}：${row.path.join('→')}`,
    ]) tr.append(el('td', String(value)));
    tbody.append(tr);
  }
  table.append(tbody);
  wrap.replaceChildren(table);
}

function renderAccounting() {
  renderAccountingSelect();
  renderLinkTable();
  renderLedger();
}

function renderAll() {
  renderChips();
  renderAnswer();
  renderRoutes();
  renderRejected();
  renderOnline();
  renderAccounting();
  status(`编排完成：${report.plans.burst ? '满档排法 ' + report.plans.burst.metrics.completion_min + ' 分钟' : '无满档排法'}；${report.plans.spread ? '低速排法 ' + report.plans.spread.metrics.run_count + ' 段' : ''}`);
}

document.querySelectorAll('[data-objective]').forEach(btn => {
  btn.onclick = () => { objective = btn.dataset.objective; renderAnswer(); };
});
get('reload').onclick = async () => {
  get('reload').disabled = true;
  try {
    const example = await fetch('/api/nightshift/example').then(r => r.json());
    doc = example;
    report = await request('nightshift/plan', example);
    accountingPlan = report.plans.burst?.id || Object.keys(report.accounting.link_slices)[0];
    renderAll();
  } catch (failure) {
    status(failure.message, true);
  } finally {
    get('reload').disabled = false;
  }
};

try {
  const example = await fetch('/api/nightshift/example').then(r => {
    if (!r.ok) throw new Error(`示例读取失败 (${r.status})`);
    return r.json();
  });
  doc = example;
  report = await request('nightshift/plan', example);
  accountingPlan = report.plans.burst?.id || Object.keys(report.accounting.link_slices)[0];
  renderAll();
} catch (failure) {
  status(failure.message, true);
}
