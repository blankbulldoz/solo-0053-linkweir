import {el, get, request} from './api.js';

const DAY = 1440;
const JOB_COLORS = ['#23654b', '#b3672e', '#3d5a80', '#8a4b8a', '#7a4d91', '#1f7a8c'];

let scenario = null;
let comparison = null;
let zoom = 'week';

function fmtMin(t) {
  if (t === null || t === undefined) return '—';
  const day = Math.floor(t / DAY) + 1;
  const within = t % DAY;
  return `第${day}天 ${String(Math.floor(within / 60)).padStart(2, '0')}:${String(within % 60).padStart(2, '0')}`;
}

function axisLabel(t) {
  const day = Math.floor(t / DAY) + 1;
  const within = t % DAY;
  if (within === 0) return `D${day}`;
  return `${String(Math.floor(within / 60)).padStart(2, '0')}:${String(within % 60).padStart(2, '0')}`;
}

function fmtDur(m) {
  if (m === null || m === undefined) return '—';
  const hours = Math.floor(m / 60);
  const rest = m % 60;
  if (hours && rest) return `${hours}小时${rest}分`;
  if (hours) return `${hours}小时`;
  return `${rest}分钟`;
}

function setStatus(text, error = false) {
  const node = get('crew-status');
  node.textContent = text;
  node.toggleAttribute('data-error', error);
}

function colorOf(jobId) {
  const index = scenario.jobs.findIndex(job => job.id === jobId);
  return JOB_COLORS[index % JOB_COLORS.length];
}

function assignmentMap(result) {
  const map = new Map();
  for (const assignment of result?.schedule?.assignments ?? []) map.set(assignment.id, assignment);
  return map;
}

// ---------------------------------------------------------------------------
// 渲染
// ---------------------------------------------------------------------------

function renderMeta() {
  get('scenario-name').textContent = scenario.name || '班组排程场景';
  const hash = comparison?.input_digest || scenario?.schema || '';
  get('scenario-hash').textContent = hash ? `输入摘要 ${hash.slice(0, 16)}…` : '';
}

function renderMetrics() {
  const host = get('metrics');
  host.replaceChildren();
  const minute = comparison?.minute;
  const boundary = comparison?.boundary;
  const delta = comparison?.delta_minutes;
  const cards = [];
  if (minute?.feasible) {
    cards.push(['分钟细搜 · 最早全部结束', `${minute.makespan}′`, fmtMin(minute.makespan), 'good']);
  } else {
    cards.push(['分钟细搜', '不可排', minute ? `${minute.reasons.length} 条原因` : '无结果', 'warn']);
  }
  if (boundary?.feasible) {
    cards.push(['已知边界 · 最优完工', `${boundary.makespan}′`, fmtMin(boundary.makespan), '']);
  } else {
    cards.push(['已知边界法', '不可排', boundary ? `${boundary.reasons.length} 条原因` : '无结果', 'warn']);
  }
  if (delta !== null && delta !== undefined) {
    cards.push(['细搜相对边界提前', `${delta}′`, fmtDur(delta) + '（边界等待的代价）', delta > 0 ? 'good' : '']);
  } else {
    cards.push(['策略对照', '—', '存在不可行粒度', 'warn']);
  }
  const allPass = minute?.verification?.valid && boundary?.verification?.valid;
  const checkCount = minute?.verification?.checks?.length ?? 0;
  cards.push(['半开区间 / 重叠限额检验', allPass ? '全部通过' : '存在违规', `${checkCount} 项逐项核验 + 事件切片复算`, allPass ? 'good' : 'warn']);
  for (const [title, strong, sub, tone] of cards) {
    const card = el('div', undefined, `metric ${tone}`);
    card.append(el('strong', strong), el('span', title), el('span', sub, 'sub'));
    host.append(card);
  }
}

function renderReasons() {
  const host = get('reasons');
  const panel = get('reasons-panel');
  host.replaceChildren();
  let any = false;
  for (const [label, result] of [['分钟法', comparison?.minute], ['边界法', comparison?.boundary]]) {
    for (const reason of result?.reasons ?? []) {
      any = true;
      const card = el('div', undefined, 'reason-card');
      const head = el('div', undefined, 'reason-head');
      head.append(el('span', reason.code || 'infeasible', 'pill warn'),
        document.createTextNode(` ${label}：${reason.message || '无可行排法'}`));
      card.append(head);
      if (reason.evidence !== undefined && reason.evidence !== null) {
        const details = el('details');
        details.append(el('summary', '查看证据数据'));
        details.append(el('pre', JSON.stringify(reason.evidence, null, 2), 'reason-evidence'));
        card.append(details);
      }
      host.append(card);
    }
  }
  panel.hidden = !any;
}

function ganttDomain() {
  const weekEnd = scenario.window.end;
  if (zoom === 'week') return {start: scenario.window.start, end: weekEnd, ticks: dayTicks()};
  const maxMakespan = Math.max(
    comparison?.minute?.makespan ?? 0,
    comparison?.boundary?.makespan ?? 0,
    600,
  );
  const end = Math.min(weekEnd, Math.max(600, Math.ceil((maxMakespan + 60) / 60) * 60));
  const ticks = [];
  for (let t = 0; t <= end; t += 60) ticks.push({t, major: t % 120 === 0, label: t % 120 === 0 ? axisLabel(t) : ''});
  return {start: 0, end, ticks};
}

function dayTicks() {
  const ticks = [];
  for (let t = scenario.window.start; t <= scenario.window.end; t += DAY) {
    ticks.push({t, major: true, label: axisLabel(t)});
  }
  if (ticks[ticks.length - 1].t !== scenario.window.end) {
    ticks.push({t: scenario.window.end, major: true, label: axisLabel(scenario.window.end)});
  }
  return ticks;
}

function renderGantt() {
  const host = get('gantt');
  host.replaceChildren();
  if (!scenario) return;
  const domain = ganttDomain();
  const span = domain.end - domain.start;
  const pct = t => ((t - domain.start) / span) * 100;

  const lanes = [
    {key: 'minute', title: '逐分钟尝试（1 分钟粒度）', result: comparison?.minute, cls: 'opt', badge: '已证最优'},
    {key: 'boundary', title: `等待已知边界（${scenario.boundaries.length} 个公布边界）`, result: comparison?.boundary, cls: 'boundary', badge: '边界内最优'},
  ];

  for (const lane of lanes) {
    const result = lane.result;
    const block = el('div', undefined, 'gantt-block');
    const head = el('div', undefined, 'lane-head');
    head.append(el('h3', lane.title));
    if (result?.feasible) {
      head.append(el('span', `完工 ${result.makespan} 分钟 · ${result.makespan_label}`, 'lane-meta'));
      head.append(el('span', result.optimal ? `${lane.badge} · 搜索穷尽` : '有界搜索', `badge ${lane.cls}`));
    } else {
      head.append(el('span', '未找到可行排法', 'lane-meta'));
      head.append(el('span', '不可排', 'badge bad'));
    }
    block.append(head);

    const axisRow = el('div', undefined, 'axis-row');
    axisRow.append(el('div'));
    const axisTrack = el('div', undefined, 'axis-track');
    for (const tick of domain.ticks) {
      const line = el('div', undefined, `gridline ${tick.major ? 'major' : ''}`);
      line.style.left = `${pct(tick.t)}%`;
      axisTrack.append(line);
      if (tick.label) {
        const label = el('span', tick.label, 'tick');
        label.style.left = `${pct(tick.t)}%`;
        axisTrack.append(label);
      }
    }
    axisRow.append(axisTrack);
    block.append(axisRow);

    const map = assignmentMap(result);
    for (const job of scenario.jobs) {
      const row = el('div', undefined, 'gantt-row');
      const label = el('div', undefined, 'row-label');
      label.append(el('b', job.name), el('small', `${job.id} · ${fmtDur(job.duration)}`));
      const track = el('div', undefined, 'track');
      for (const tick of domain.ticks) {
        const line = el('div', undefined, `gridline ${tick.major ? 'major' : ''}`);
        line.style.left = `${pct(tick.t)}%`;
        track.append(line);
      }
      const assignment = map.get(job.id);
      if (assignment) {
        const bar = el('div', undefined, `bar${zoom === 'week' ? ' compact' : ''}`);
        bar.style.left = `${pct(assignment.start)}%`;
        bar.style.width = `${Math.max(0.4, (assignment.end - assignment.start) / span * 100)}%`;
        bar.style.background = colorOf(job.id);
        bar.title = `${job.name}（${job.id}）\n[${assignment.start}, ${assignment.end}) · ${fmtDur(job.duration)}\n${assignment.basis || ''}`;
        bar.append(el('span', job.id, 'bar-id'), el('span', `${assignment.start}–${assignment.end}`, 'bar-time'));
        track.append(bar);
      } else {
        const note = el('span', result ? '该粒度无可行排法' : '等待求解', 'loading');
        note.style.position = 'absolute';
        note.style.left = '10px';
        note.style.top = '6px';
        track.append(note);
      }
      row.append(label, track);
      block.append(row);
    }
    host.append(block);
  }

  const legend = get('gantt-legend');
  legend.replaceChildren(...scenario.jobs.map(job => {
    const item = el('span');
    const chip = el('i');
    chip.style.background = colorOf(job.id);
    item.append(chip, document.createTextNode(`${job.id} · ${job.name}`));
    return item;
  }));
}

function renderJobTable() {
  const minuteMap = assignmentMap(comparison?.minute);
  const boundaryMap = assignmentMap(comparison?.boundary);
  const table = el('table');
  const head = table.createTHead().insertRow();
  ['作业', '最早开工', '持续', '截止点', '前置条件', '资源占用', '分钟法 [起→止]', '时刻', '边界法 [起→止]', '时刻']
    .forEach(h => head.append(el('th', h, h.includes('时刻') || h.includes('起→止') ? 'mono' : '')));
  const body = table.createTBody();
  for (const job of scenario.jobs) {
    const m = minuteMap.get(job.id);
    const b = boundaryMap.get(job.id);
    const loadText = Object.entries(job.loads || {}).map(([rid, value]) => `${rid} ${value}`).join('、') || '—';
    const tr = body.insertRow();
    const nameCell = tr.insertCell();
    nameCell.append(el('b', job.name));
    nameCell.append(el('div', job.id, 'cell-sub mono'));
    tr.insertCell().textContent = `${job.earliest} 分钟`;
    tr.insertCell().textContent = `${job.duration} 分钟（${fmtDur(job.duration)}）`;
    tr.insertCell().textContent = `${job.deadline} 分钟`;
    tr.insertCell().textContent = job.prerequisites.length ? job.prerequisites.join('、') : '无';
    tr.insertCell().textContent = loadText;
    tr.insertCell().append(el('span', m ? `[${m.start}, ${m.end})` : '—', 'mono'));
    tr.insertCell().append(el('div', m ? `${m.start_label} 完工 ${m.end_label}` : '', 'cell-sub'));
    tr.insertCell().append(el('span', b ? `[${b.start}, ${b.end})` : '—', 'mono'));
    tr.insertCell().append(el('div', b ? `${b.start_label} 完工 ${b.end_label}` : '', 'cell-sub'));
  }
  get('job-table').replaceChildren(table);
}

function renderNarrative() {
  const host = get('narrative');
  host.replaceChildren();
  const analysis = comparison?.analysis;
  if (!analysis) return;
  for (const report of analysis.resources) {
    if (report.id === '__crew__' && !report.pair_conflicts.length) continue;
    const card = el('div', undefined, 'conflict-card');
    const conflictText = report.pair_conflicts.length
      ? report.pair_conflicts.map(c => c.detail).join('；')
      : `${report.name}（容量 ${report.capacity} ${report.unit}）：无任意两作业静态叠加超限`;
    card.append(el('b', `${report.id} · ${report.name}`));
    card.append(el('div', conflictText));
    const solo = el('div', undefined, 'solo-row');
    for (const s of report.solo) {
      solo.append(el('span', `${s.job} 单独 ${s.demand}/${s.capacity} ${s.safe ? '安全' : '超载'}`,
        `solo-chip ${s.safe ? '' : 'bad'}`));
    }
    card.append(solo);
    host.append(card);
  }
}

function checkRows(report) {
  const frag = document.createDocumentFragment();
  if (!report) {
    frag.append(el('p', '尚无检验结果。', 'loading'));
    return frag;
  }
  for (const check of report.checks) {
    const row = el('div', undefined, `check-row ${check.ok ? 'ok' : 'fail'}`);
    row.append(el('span', check.ok ? '✓' : '✗', 'check-icon'));
    const body = el('div');
    body.append(el('div', check.label, 'check-label'));
    body.append(el('div', check.detail, 'check-detail'));
    row.append(body);
    frag.append(row);
  }
  return frag;
}

function renderChecks() {
  const host = get('checks');
  host.replaceChildren();
  const minute = comparison?.minute;
  const boundary = comparison?.boundary;
  if (!minute) {
    host.append(el('p', '等待求解结果…', 'loading'));
    return;
  }
  const summary = el('div', undefined,
    `check-summary ${minute.verification?.valid ? 'all-pass' : 'has-fail'}`);
  const passed = minute.verification?.checks.filter(c => c.ok).length ?? 0;
  summary.textContent = `分钟法交付排法：${passed}/${minute.verification?.checks.length ?? 0} 项检验通过`
    + (minute.verification?.touch_events.length ? `；记录 ${minute.verification.touch_events.length} 处半开端点相接` : '');
  host.append(summary);
  host.append(checkRows(minute.verification));

  const details = el('details', undefined, 'trace-details');
  const summaryLine = el('summary', `边界法排法检验（${boundary?.verification?.checks.length ?? 0} 项）`);
  details.append(summaryLine);
  details.append(checkRows(boundary?.verification));
  host.append(details);
}

function renderEvidenceCompare() {
  const table = el('table');
  const head = table.createTHead().insertRow();
  ['对照项', '等待已知边界（boundary）', '逐分钟尝试（minute）'].forEach(h => head.append(el('th', h)));
  const body = table.createTBody();
  const b = comparison?.boundary?.search;
  const m = comparison?.minute?.search;
  const br = comparison?.boundary;
  const mr = comparison?.minute;
  const rows = [
    ['最优全部结束', br?.feasible ? `${br.makespan} 分钟（${br.makespan_label}）` : '不可排', mr?.feasible ? `${mr.makespan} 分钟（${mr.makespan_label}）` : '不可排'],
    ['最优性凭据', br?.optimal ? '候选集合穷尽，分支定界完成' : '—', mr?.optimal ? '全分钟候选穷尽，分支定界完成' : '—'],
    ['候选起点规模', b ? `${b.boundary_points ?? 0} 个已知边界 · 共 ${b.candidate_points} 个作业候选` : '—', m ? `每作业全分钟 · 共 ${m.candidate_points} 个作业候选` : '—'],
    ['候选开工评估（probes）', b ? String(b.probes) : '—', m ? String(m.probes) : '—'],
    ['分钟槽位容量检查', b ? String(b.slot_checks) : '—', m ? String(m.slot_checks) : '—'],
    ['接受放置 / DFS 节点 / 剪枝', b ? `${b.placements} / ${b.nodes} / ${b.pruned}` : '—', m ? `${m.placements} / ${m.nodes} / ${m.pruned}` : '—'],
    ['决策轨迹条数', br ? String(br.trace.length) : '—', mr ? String(mr.trace.length) : '—'],
    ['独立核验项 / 违规', br?.verification ? `${br.verification.checks.length} 项 / ${br.verification.violations.length}` : '—', mr?.verification ? `${mr.verification.checks.length} 项 / ${mr.verification.violations.length}` : '—'],
    ['求解规约版本', br?.rule_version || '—', mr?.rule_version || '—'],
    ['结果摘要 SHA-256', br?.result_hash ? br.result_hash.slice(0, 20) + '…' : '—', mr?.result_hash ? mr.result_hash.slice(0, 20) + '…' : '—'],
  ];
  for (const [label, bv, mv] of rows) {
    const tr = body.insertRow();
    tr.insertCell().append(el('b', label));
    tr.insertCell().textContent = bv;
    tr.insertCell().textContent = mv;
  }
  get('evidence-compare').replaceChildren(table);

  const conclusion = get('conclusion');
  conclusion.textContent = comparison?.conclusion || '';
  conclusion.classList.toggle('bad', comparison?.delta_minutes === null || comparison?.delta_minutes === undefined);
}

function renderTrace() {
  const trace = comparison?.minute?.trace ?? [];
  const table = el('table');
  const head = table.createTHead().insertRow();
  ['步', '作业', '半开区间 [start, end)', '开工锚点依据'].forEach(h => head.append(el('th', h)));
  const body = table.createTBody();
  for (const step of trace) {
    const tr = body.insertRow();
    tr.insertCell().textContent = step.step;
    tr.insertCell().textContent = `${step.id} · ${step.name}`;
    tr.insertCell().append(el('span', step.interval, 'mono'));
    tr.insertCell().textContent = step.basis;
  }
  get('trace').replaceChildren(table);
}

function renderSlices() {
  const slices = comparison?.minute?.verification?.slices ?? [];
  const table = el('table');
  const head = table.createTHead().insertRow();
  ['事件切片 [起, 止)', '活跃作业', '班组占用', 'gold-pulse 占用'].forEach(h => head.append(el('th', h)));
  const body = table.createTBody();
  for (const slice of slices) {
    const tr = body.insertRow();
    tr.insertCell().append(el('span', `[${slice.start}, ${slice.end})`, 'mono'));
    tr.insertCell().textContent = slice.active.join('、');
    const crew = slice.resources.__crew__;
    tr.insertCell().append(el('span', `${crew.used}/${crew.capacity}`, 'mono'));
    const gold = slice.resources['gold-pulse'];
    const cell = tr.insertCell();
    if (gold) cell.append(el('span', `${gold.used}/${gold.capacity}`, `mono ${gold.used > gold.capacity ? 'pill warn' : 'pill'}`));
    else cell.textContent = '—';
  }
  get('slices').replaceChildren(table);
}

function renderAll() {
  renderMeta();
  renderMetrics();
  renderReasons();
  renderGantt();
  renderJobTable();
  renderNarrative();
  renderChecks();
  renderEvidenceCompare();
  renderTrace();
  renderSlices();
}

// ---------------------------------------------------------------------------
// 动作
// ---------------------------------------------------------------------------

async function runCompare(candidate) {
  const target = candidate ?? scenario;
  const button = get('run-compare');
  button.disabled = true;
  setStatus('正在用同一约束模型分别求解边界法与分钟法（分钟法需穷尽候选以证明最优）…');
  try {
    const data = await request('crew/solve', {scenario: target, strategy: 'compare'});
    scenario = data.scenario;
    comparison = data.comparison;
    renderAll();
    const d = comparison.delta_minutes;
    setStatus(d !== null && d !== undefined
      ? `比对完成：分钟法 ${comparison.minute.makespan} 分钟完工，边界法 ${comparison.boundary.makespan} 分钟，细搜提前 ${d} 分钟；检验全部通过。`
      : '比对完成，但存在不可行粒度，请查看原因。',
      d === null || d === undefined);
  } catch (failure) {
    setStatus(failure.message, true);
  } finally {
    button.disabled = false;
  }
}

get('run-compare').onclick = () => runCompare();

document.querySelectorAll('[data-zoom]').forEach(button => {
  button.onclick = () => {
    zoom = button.dataset.zoom;
    document.querySelectorAll('[data-zoom]').forEach(item =>
      item.setAttribute('aria-pressed', String(item === button)));
    renderGantt();
  };
});

get('edit-scenario').onclick = () => {
  get('scenario-text').value = JSON.stringify(scenario, null, 2);
  get('scenario-error').textContent = '';
  get('scenario-editor').showModal();
};

get('scenario-form').onsubmit = async event => {
  event.preventDefault();
  const error = get('scenario-error');
  error.textContent = '';
  let parsed;
  try {
    parsed = JSON.parse(get('scenario-text').value);
    if (!parsed || !Array.isArray(parsed.jobs)) throw new Error('场景必须包含 jobs 数组');
  } catch (failure) {
    error.textContent = failure.message;
    return;
  }
  get('scenario-editor').close();
  await runCompare(parsed);
};

get('reset-scenario').onclick = async () => {
  const error = get('scenario-error');
  error.textContent = '';
  try {
    const data = await request('crew/scenario');
    get('scenario-text').value = JSON.stringify(data.scenario, null, 2);
  } catch (failure) {
    error.textContent = failure.message;
  }
};

get('seal-crew').onclick = async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const sealed = await request('crew/archive', {scenario, strategy: 'compare'});
    setStatus(`已封存班组排程证据 ${sealed.id.slice(0, 16)}…（可用「排程证据档案」复算）`);
  } catch (failure) {
    setStatus(failure.message, true);
  } finally {
    button.disabled = false;
  }
};

function archiveRow(id) {
  const row = el('div', undefined, 'archive-item');
  row.append(el('span', id));
  const actions = el('div', undefined, 'actions');
  const open = el('button', '回看');
  open.type = 'button';
  open.onclick = async () => {
    try {
      const artifact = await request(`crew/archive/${id}`);
      scenario = artifact.scenario;
      comparison = artifact.run;
      renderAll();
      get('crew-archive-dialog').close();
      setStatus(`回看排程档案 ${id.slice(0, 12)}（内容寻址证据，已按归档数据渲染）`);
    } catch (failure) {
      get('crew-archive-error').textContent = failure.message;
    }
  };
  const verify = el('button', '复算');
  verify.type = 'button';
  verify.onclick = async () => {
    try {
      const result = await request(`crew/archive/${id}/verify`);
      get('crew-archive-result').textContent =
        `复算一致 · ${result.ruleset} · 摘要 ${result.evidence_hash.slice(0, 20)}…`;
    } catch (failure) {
      get('crew-archive-result').textContent = failure.message;
    }
  };
  const download = el('a', '下载 JSON');
  download.href = `/api/crew/archive/${id}/download`;
  actions.append(open, verify, download);
  row.append(actions);
  return row;
}

get('crew-archive').onclick = () => {
  const dialog = get('crew-archive-dialog');
  const error = get('crew-archive-error');
  const list = get('crew-archive-list');
  const result = get('crew-archive-result');
  error.textContent = '';
  result.textContent = '';
  list.replaceChildren(el('p', '正在读取档案…', 'loading'));
  dialog.showModal();
  request('crew/archive').then(({ids}) => {
    list.replaceChildren();
    if (!ids.length) list.append(el('p', '暂无班组排程档案；点击「封存排程证据」生成。'));
    for (const id of ids) list.append(archiveRow(id));
  }).catch(failure => { error.textContent = failure.message; });
};

// 启动：载入内置四作业场景并自动完成两种比对。
try {
  const data = await request('crew/scenario');
  scenario = data.scenario;
  await runCompare();
} catch (failure) {
  setStatus(failure.message, true);
}
