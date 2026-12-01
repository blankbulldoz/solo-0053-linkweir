import {el, get, request} from './api.js';

let notes = null;
let lastReport = null;
let loaded = false;
let running = false;

const STATUS_LABEL = {
  ambiguous: '两套以上解释', explained: '单一解释', contradictory: '矛盾·无解',
  identified: '已识别', tightened: '已收窄', unresolved: '待核查',
  supported: '支持上限', indeterminate: '跨上限·不能定论', unsupported: '超上限',
};
const STATUS_CLS = {
  ambiguous: 'amber', explained: 'green', contradictory: 'red',
  identified: 'green', tightened: 'blue', unresolved: 'gray',
  supported: 'green', indeterminate: 'amber', unsupported: 'red',
};

function num(value, digits = 2) {
  if (value == null) return '—';
  return String(Number(value.toFixed(digits)));
}

function badge(text, cls) {
  return el('span', text, `badge ${cls || 'gray'}`);
}

function richTable(headers, rows) {
  const table = el('table');
  const head = table.createTHead().insertRow();
  headers.forEach(header => head.append(el('th', header)));
  const body = table.createTBody();
  for (const row of rows) body.append(buildRow(row));
  return table;
}

function buildRow(values) {
  const tr = document.createElement('tr');
  for (const content of values) {
    const td = document.createElement('td');
    if (content instanceof Node) td.append(content);
    else td.textContent = content === undefined || content === null ? '—' : String(content);
    tr.append(td);
  }
  return tr;
}

function setStatus(text, error = false) {
  get('probe-status').textContent = text;
  get('probe-status').toggleAttribute('data-error', error);
  get('probe-error').textContent = error ? text : '';
}

async function probeContext() {
  const view = window.linkweirView;
  if (view && view.snapshot && view.plan) return {snapshot: view.snapshot, plan: view.plan};
  const example = await request('example');
  return {snapshot: example.snapshot, plan: example.plan};
}

function fillPathSelect(paths, selected) {
  const select = get('refine-path');
  select.replaceChildren(...paths.map(path => {
    const option = document.createElement('option');
    option.value = path.id;
    option.textContent = `${path.id} · ${path.name}`;
    return option;
  }));
  if (selected) select.value = selected;
}

async function loadExample() {
  const data = await request('probes/example');
  notes = data;
  get('probe-text').value = JSON.stringify(data, null, 2);
  fillPathSelect(data.paths);
  loaded = true;
}

async function runCalibration(refine) {
  if (running) return;
  running = true;
  const buttons = ['probe-run', 'refine-run'].map(id => get(id));
  buttons.forEach(button => { button.disabled = true; });
  setStatus(refine ? `正在按补测 ${refine.path} 重算…` : '正在校准探针笔记…');
  try {
    let parsed;
    try {
      parsed = JSON.parse(get('probe-text').value);
    } catch (failure) {
      throw new Error(`笔记 JSON 无法解析：${failure.message}`);
    }
    const context = await probeContext();
    const payload = {notes: parsed, ...context};
    if (refine) payload.refine = refine;
    const report = await request('probes/calibrate', payload);
    lastReport = report;
    notes = parsed;
    render(report, refine);
    get('probe-download').disabled = false;
    const cal = report.calibration;
    setStatus(refine
      ? `已加入补测 ${refine.path}（${refine.measured}±${refine.error} ms）：${cal.summary.identified_spans.length} 条边已识别，矛盾观测 ${cal.summary.contradictory} 条`
      : `校准完成：${cal.summary.observations} 条观测 · ${cal.summary.ambiguous.length} 条多解释 · ${cal.summary.contradictory} 条矛盾 · ${cal.summary.identified_spans.length} 条边已识别`);
  } catch (failure) {
    setStatus(failure.message, true);
  } finally {
    running = false;
    buttons.forEach(button => { button.disabled = false; });
  }
}

function renderVerdict(report, refine) {
  const cal = report.calibration;
  const base = report.base_calibration;
  const capChecks = report.refined_cap_checks || report.cap_checks || [];
  const container = get('probe-verdict');
  container.replaceChildren();
  const indeterminate = capChecks.filter(check => check.conclusion !== 'supported');
  const warn = base.contradictions.length > 0 || indeterminate.length > 0;
  container.className = `probe-verdict ${warn ? 'warn' : 'ok'}`;

  const title = el('div', undefined, 'verdict-title');
  title.append(el('strong', refine ? `补测试算：${refine.path}（${refine.measured}±${refine.error} ms）` : '离线校准结论（基于当前笔记）'));
  title.append(badge(`矛盾 ${base.summary.contradictory}`, base.summary.contradictory ? 'red' : 'green'));
  title.append(badge(`多解释观测 ${base.summary.ambiguous.length}`, base.summary.ambiguous.length ? 'amber' : 'green'));
  title.append(badge(`维护排除 ${base.summary.maintenance_barred_candidates}`, base.summary.maintenance_barred_candidates ? 'amber' : 'gray'));
  container.append(title);

  const lines = [];
  if (base.contradictions.length) {
    lines.push(`互相矛盾、已隔离不参与推导：${base.contradictions.map(item => `\`${item.observation}\`（${item.kind}）`).join('、')}；需值班员复核时钟/单位/路径标签后重录。`);
  }
  const g1 = base.observations.find(o => o.id === 'note-g1-a');
  if (g1) {
    lines.push(`并行线歧义：\`note-g1-a\` 同时有 ${g1.feasible_paths.map(p => `\`${p}\``).join(' 与 ')} 两套区间可行解释（分别经 \`fn-a\`、\`fn-b\`），现有笔记不能识别这对并行边。`);
  }
  const barred = base.maintenance_exclusions[0];
  if (barred) {
    lines.push(`维护规则：\`${barred.observation}\` 的候选路径 \`${barred.path}\` 含停用线路 \`${barred.span}\`（作业 ${barred.orders.join('、')}），已排除，不得用于解释。`);
  }
  for (const check of indeterminate) {
    const route = check.conservative_route;
    lines.push(`业务上限 \`${check.demand}\`（${check.name}，${check.limit} ms）：${STATUS_LABEL[check.conclusion]}；最稳路径 \`${route.path.join(' → ')}\` 区间 [${num(route.interval[0])}, ${num(route.interval[1])}] ms。`);
  }
  if (report.carrying) {
    const c = report.carrying.conservative.summary.minutes.blocked ?? 0;
    const n = report.carrying.nominal.summary.minutes.blocked ?? 0;
    let text = `现行承载：标称时延画像阻断 ${n} 需求分钟；保留保守区间上界画像阻断 ${c} 需求分钟（${c - n >= 0 ? '+' : ''}${c - n}）。`;
    if (report.carrying.refined) {
      const r = report.carrying.refined.summary.minutes.blocked ?? 0;
      const d = report.carrying.delta_refined_vs_conservative.blocked_minutes;
      text += ` 本次补测后 ${r} 分钟（较保守 ${d >= 0 ? '+' : ''}${d}）。`;
    }
    lines.push(text);
  }
  for (const line of lines) {
    const p = el('p');
    p.innerHTML = line.replace(/`([^`]+)`/g, '<code>$1</code>');
    container.append(p);
  }
}

function renderMetrics(report) {
  const cal = report.calibration;
  const minutes = report.carrying?.conservative?.summary?.minutes || {};
  const refinedMinutes = report.carrying?.refined?.summary?.minutes;
  const cards = [
    ['端到端观测', cal.summary.observations, '条'],
    ['矛盾隔离', cal.summary.contradictory, '条'],
    ['多解释观测', cal.summary.ambiguous.length, '条'],
    ['已识别线路', `${cal.summary.identified_spans.length}/${cal.ranges.length}`, '条'],
    ['保守口径阻断', minutes.blocked ?? '—', '需求分钟'],
    [refinedMinutes ? '补测后阻断' : '标称口径阻断', refinedMinutes ? (refinedMinutes.blocked ?? '—')
      : (report.carrying?.nominal?.summary?.minutes.blocked ?? '—'), '需求分钟'],
  ];
  get('probe-metrics').replaceChildren(...cards.map(([label, value, unit]) => {
    const item = el('div', undefined, 'metric');
    item.append(el('strong', String(value)), el('span', `${label} · ${unit}`));
    return item;
  }));
}

function candidateChip(candidate) {
  let cls = 'feasible';
  if (candidate.state === 'excluded_maintenance' || candidate.state === 'excluded_available') cls = 'excluded';
  else if (candidate.state === 'infeasible_interval' || !candidate.feasible) cls = 'infeasible';
  const node = el('span', undefined, `chip ${cls}`);
  node.append(el('b', candidate.path));
  let detail;
  if (candidate.state === 'excluded_maintenance') {
    detail = `维护排除 ${candidate.blockers.map(b => `${b.span}(${b.orders.join('/')})`).join('、')}`;
  } else if (candidate.state === 'excluded_available') {
    detail = `当天不可用 ${candidate.blockers.map(b => b.span).join('、')}`;
  } else if (candidate.state === 'infeasible_interval') {
    detail = `区间无解 · 先验和 ${candidate.prior_sum[0]}~${candidate.prior_sum[1]}`;
  } else {
    detail = `校准和 ${num(candidate.calibrated_sum[0])}~${num(candidate.calibrated_sum[1])}`;
  }
  node.append(el('span', detail, 'sum'));
  node.title = candidate.name || '';
  return node;
}

function renderObservations(cal) {
  const rows = cal.observations.map(obs => {
    const titleCell = document.createElement('div');
    titleCell.append(el('strong', obs.id), el('small', obs.group || '未分组'));
    if (obs.note) titleCell.append(el('small', obs.note));
    const interval = `[${num(obs.interval[0])}, ${num(obs.interval[1])}]`;
    const statusCell = document.createElement('div');
    statusCell.append(badge(STATUS_LABEL[obs.status] || obs.status, STATUS_CLS[obs.status] || 'gray'));
    if (obs.supplement) statusCell.append(el('small', '本次补测'));
    const chips = el('div', undefined, 'chip-row');
    obs.candidates.forEach(candidate => chips.append(candidateChip(candidate)));
    return [titleCell, obs.at == null ? '—' : obs.at, interval, statusCell, chips];
  });
  get('probe-obs').replaceChildren(richTable(['观测 / 分组 / 备注', '时刻', '区间 ms', '裁定', '候选路径解释'], rows));
}

function renderRanges(cal) {
  const allEndpoints = cal.ranges.flatMap(row => [...row.prior, ...row.range]);
  const scaleLo = Math.min(...allEndpoints);
  const scaleHi = Math.max(...allEndpoints);
  const span = scaleHi - scaleLo || 1;
  const pct = value => ((value - scaleLo) / span) * 100;
  const rows = cal.ranges.map(row => {
    const idCell = document.createElement('div');
    idCell.append(el('code', row.span), el('small', row.nominal != null ? `标称 ${row.nominal} ms` : ''));
    const rangeCell = document.createElement('div');
    rangeCell.append(el('code', `[${num(row.range[0])}, ${num(row.range[1])}] ms`),
      el('div', undefined, 'range-num'));
    rangeCell.lastChild.textContent = `先验 [${num(row.prior[0])}, ${num(row.prior[1])}] · 宽 ${num(row.width)}`;
    const bar = el('div', undefined, 'range-bar');
    const priorBand = el('span', undefined, 'band');
    priorBand.style.left = `${pct(row.prior[0])}%`;
    priorBand.style.width = `${Math.max(0.6, pct(row.prior[1]) - pct(row.prior[0]))}%`;
    const calBand = el('span', undefined, `cal ${row.status === 'identified' ? 'tight' : ''}`);
    calBand.style.left = `${pct(row.range[0])}%`;
    calBand.style.width = `${Math.max(0.6, pct(row.range[1]) - pct(row.range[0]))}%`;
    const barCell = document.createElement('div');
    barCell.append(bar, el('div', `统一刻度 ${num(scaleLo, 1)}–${num(scaleHi, 1)} ms · 浅=先验 深=校准`, 'range-num'));
    const statusCell = badge(`${STATUS_LABEL[row.status]} · 收窄 ${Math.round(row.reduction * 100)}%`,
      STATUS_CLS[row.status]);
    return [idCell, row.name, rangeCell, barCell, statusCell];
  });
  get('probe-ranges').replaceChildren(
    richTable(['线路', '名称', '校准区间', '区间刻度条', '识别状态'], rows));
}

function renderCap(report) {
  const checks = report.refined_cap_checks || report.cap_checks || [];
  const rows = checks.map(check => {
    const route = check.conservative_route;
    const routeCell = document.createElement('div');
    routeCell.append(el('code', route.path.join(' → ')),
      el('div', undefined, 'range-num'));
    routeCell.lastChild.textContent = `[${num(route.interval[0])}, ${num(route.interval[1])}] ms · ${route.verdict === 'within_cap' ? '上界≤上限' : route.verdict === 'over_cap' ? '下界>上限' : '跨过上限'}`;
    const current = check.current_path ? check.current_path.join(' → ') : '—';
    const bearing = `${current}${check.current_blocked_minutes ? ` · 阻断 ${check.current_blocked_minutes} 分` : ''}`;
    return [
      `${check.demand} · ${check.name}`,
      `${check.limit} ms`,
      badge(STATUS_LABEL[check.conclusion], STATUS_CLS[check.conclusion]),
      routeCell,
      bearing,
    ];
  });
  get('probe-cap').replaceChildren(richTable(['需求', '上限', '结论', '保守最稳路径', '标称现行承载'], rows));
}

function carryCard(title, minutes, deltaHtml, cls) {
  const card = el('div', undefined, `carry-card ${cls || ''}`);
  card.append(el('h4', title));
  const nums = el('div', undefined, 'nums');
  for (const [label, key] of [['承载', 'routed'], ['阻断', 'blocked']]) {
    const cell = el('div');
    cell.append(el('strong', String(minutes[key] ?? 0)), el('span', `${label}需求分钟`));
    nums.append(cell);
  }
  card.append(nums);
  if (deltaHtml) card.append(deltaHtml);
  return card;
}

function deltaNode(text, kind) {
  return el('div', text, `delta ${kind}`);
}

function renderCarrying(report) {
  const carrying = report.carrying;
  const host = get('probe-carrying');
  host.replaceChildren();
  if (!carrying) {
    host.append(el('p', '（未提供拓扑/草案，跳过承载对照）'));
    return;
  }
  const grid = el('div', undefined, 'carry-grid');
  const nomBlocked = carrying.nominal.summary.minutes.blocked ?? 0;
  const conBlocked = carrying.conservative.summary.minutes.blocked ?? 0;
  grid.append(carryCard('① 标称配置时延', carrying.nominal.summary.minutes,
    deltaNode(`基准阻断 ${nomBlocked} 分钟`, 'flat')));
  grid.append(carryCard('② 保留保守区间（上界取整）', carrying.conservative.summary.minutes,
    deltaNode(`较标称 ${conBlocked - nomBlocked >= 0 ? '+' : ''}${conBlocked - nomBlocked} 阻断分钟`,
      conBlocked > nomBlocked ? 'up' : 'down'), 'conservative'));
  if (carrying.refined) {
    const refBlocked = carrying.refined.summary.minutes.blocked ?? 0;
    const d = carrying.delta_refined_vs_conservative.blocked_minutes;
    const target = report.refine?.path || '';
    grid.append(carryCard(`③ 优先补测后（${target}）`, carrying.refined.summary.minutes,
      deltaNode(`较保守 ${d >= 0 ? '+' : ''}${d} 阻断分钟`, d < 0 ? 'down' : d > 0 ? 'up' : 'flat'), 'refined'));
  }
  host.append(grid);

  const names = new Map((report.cap_checks || []).map(check => [check.demand, check.name]));
  const ids = new Set([
    ...Object.keys(carrying.nominal.demand_minutes),
    ...Object.keys(carrying.conservative.demand_minutes),
    ...(carrying.refined ? Object.keys(carrying.refined.demand_minutes) : []),
  ]);
  const rows = [...ids].sort().map(id => [
    `${id}${names.has(id) ? ` · ${names.get(id)}` : ''}`,
    carrying.nominal.demand_minutes[id]?.blocked ?? 0,
    carrying.conservative.demand_minutes[id]?.blocked ?? 0,
    carrying.refined ? (carrying.refined.demand_minutes[id]?.blocked ?? 0) : '—',
  ]);
  const wrap = el('div', undefined, 'carry-table-wrap');
  wrap.append(richTable(['需求（阻断需求分钟）', '标称', '保守区间', '补测后'], rows));
  host.append(wrap);
}

function renderOptions(report) {
  const options = report.refinement_options || [];
  const selected = report.refine?.path;
  const table = el('table');
  const head = table.createTHead().insertRow();
  ['#', '路径', '当前区间 ms', '建议补测 ms', '补测后阻断', '恢复分钟', '收窄边'].forEach(h => head.append(el('th', h)));
  const tbody = table.createTBody();
  options.forEach((option, index) => {
    const tr = buildRow([
      String(index + 1),
      document.createTextNode(`${option.path} · ${option.name}`),
      `[${num(option.current_sum[0])}, ${num(option.current_sum[1])}]`,
      `${option.suggested.measured}±${option.suggested.error}`,
      option.blocked_minutes,
      badge(`${option.recovered_blocked_minutes >= 0 ? '+' : ''}${option.recovered_blocked_minutes}`,
        option.recovered_blocked_minutes > 0 ? 'green' : 'gray'),
      option.width_gains.length ? option.width_gains.map(g => g.span).join('、') : '整径约束·各边仍不可识别',
    ]);
    tr.classList.add('option-row');
    if (selected === option.path) tr.classList.add('selected');
    tr.tabIndex = 0;
    const fill = () => {
      get('refine-path').value = option.path;
      get('refine-measured').value = option.suggested.measured;
      get('refine-error').value = option.suggested.error;
      get('refine-at').value = 90;
      document.querySelectorAll('#probe-options tr.option-row').forEach(item => item.classList.remove('selected'));
      tr.classList.add('selected');
    };
    tr.onclick = () => {
      fill();
      runCalibration({path: option.path, measured: option.suggested.measured,
        error: option.suggested.error, at: 90});
    };
    tr.onkeydown = event => { if (event.key === 'Enter') tr.click(); };
    tbody.append(tr);
  });
  get('probe-options').replaceChildren(table);
}

function render(report, refine) {
  renderVerdict(report, refine);
  renderMetrics(report);
  renderObservations(report.calibration);
  renderRanges(report.calibration);
  renderCap(report);
  renderCarrying(report);
  renderOptions(report);
}

function refineFromForm() {
  const path = get('refine-path').value;
  const measured = Number(get('refine-measured').value);
  const error = Number(get('refine-error').value);
  const atRaw = get('refine-at').value;
  if (!path) throw new Error('请选择补测路径');
  if (!Number.isFinite(measured) || !Number.isFinite(error) || error < 0) {
    throw new Error('补测测得值与误差半宽必须是有效非负数值');
  }
  const at = atRaw === '' ? null : Number(atRaw);
  if (at != null && (!Number.isInteger(at) || at < 0 || at > 10080)) {
    throw new Error('补测时刻必须是 0–10080 的整数分钟');
  }
  return {path, measured, error, at};
}

get('probe-nav').onclick = async () => {
  get('main').hidden = true;
  get('probe-view').hidden = false;
  window.scrollTo(0, 0);
  if (!loaded) {
    try {
      setStatus('正在载入合成探针笔记…');
      await loadExample();
      await runCalibration(null);
    } catch (failure) {
      setStatus(failure.message, true);
    }
  }
};
get('probe-back').onclick = () => {
  get('probe-view').hidden = true;
  get('main').hidden = false;
};
get('probe-load').onclick = async () => {
  try {
    await loadExample();
    await runCalibration(null);
  } catch (failure) {
    setStatus(failure.message, true);
  }
};
get('probe-run').onclick = () => runCalibration(null);
get('refine-run').onclick = () => {
  try {
    runCalibration(refineFromForm());
  } catch (failure) {
    setStatus(failure.message, true);
  }
};
get('refine-clear').onclick = () => runCalibration(null);
get('probe-download').onclick = () => {
  if (!lastReport) return;
  const blob = new Blob([JSON.stringify(lastReport, null, 2)], {type: 'application/json'});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'probe-calibration-report.json';
  link.click();
  URL.revokeObjectURL(link.href);
};
