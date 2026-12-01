import {el, get, request} from './api.js';
import {showLibrary, showArchive} from './library.js';
import {drawSummary, drawSupport, drawTickets} from './readout.js';
import {drawTimeline} from './timeline.js';
import {paint} from './topology.js';
import {activeCurve, hasCurves, originText, renderCurveSwitch, renderExhaustion, runProbe} from './growth.js';

let view;
let segment = 0;
let mode = 'rehearsal';
let selected;
let curveIndex = 0;
let archiveId;

function status(text, error = false) {
  get('status').textContent = text;
  get('status').toggleAttribute('data-error', error);
}

function resultRows() {
  return hasCurves(view.result) ? activeCurve(view.result, curveIndex).slices : view.result.slices;
}

function drawMap() {
  if (!view) return;
  const slice = resultRows()[segment][mode];
  const path = slice.tickets.find(ticket => ticket.id === selected)?.path ?? [];
  paint(get('map'), view.snapshot, slice.links, path);
}

function draw() {
  const rows = resultRows();
  const row = rows[segment];
  const slice = row[mode];
  if (!slice.tickets.some(ticket => ticket.id === selected)) selected = slice.tickets[0]?.id;
  drawTimeline(rows, segment, mode, index => { segment = index; draw(); });
  drawTickets(view.snapshot, slice, selected, id => { selected = id; draw(); });
  drawSupport(slice, mode === 'baseline' ? row.baseline_risks : row.risks, new Map(view.plan.orders.map(order => [order.id, order.name])));
  const change = mode === 'rehearsal' && row.changes.find(item => item.id === selected);
  if (change) {
    const labels = {lost:'较维护前新增阻断', restored:'较维护前恢复', rerouted:'较维护前改道', changed_blocker:'较维护前阻断条件变化', joined:'增长后新上线', left:'增长后下线'};
    const note = document.createElement('p');
    note.textContent = labels[change.kind] + (change.before.length ? ` · 原路径 ${change.before.join(' → ')}` : '');
    get('detail').append(note);
  }
  const ticket = slice.tickets.find(item => item.id === selected);
  if (ticket?.origin) get('detail').append(el('p', originText(ticket.origin), 'origin-note'));
  drawMap();
}

function drawGrowthBar() {
  const bar = get('growth-bar');
  const growth = hasCurves(view.result);
  bar.hidden = !growth;
  if (!growth) return;
  const chooseCurve = index => {
    curveIndex = index;
    segment = 0;
    selected = undefined;
    const firstLost = resultRows().findIndex(row => row.changes.some(change => change.kind === 'lost'));
    segment = Math.max(0, firstLost);
    renderCurveSwitch(view.result, curveIndex, chooseCurve);
    renderExhaustion(activeCurve(view.result, curveIndex));
    get('probe-minute').max = view.plan.window.end - 1;
    drawSummary(view.result, curveIndex);
    draw();
  };
  renderCurveSwitch(view.result, curveIndex, chooseCurve);
  renderExhaustion(activeCurve(view.result, curveIndex));
  get('probe-minute').max = view.plan.window.end - 1;
}

function load(state, sealedId) {
  view = state;
  archiveId = sealedId;
  mode = 'rehearsal';
  curveIndex = 0;
  document.querySelectorAll('[data-mode]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.mode === mode)));
  const rows = resultRows();
  const firstBlocked = rows.findIndex(row => row.changes.some(change => change.kind === 'lost'));
  segment = Math.max(0, firstBlocked);
  selected = undefined;
  get('network').textContent = view.snapshot.name;
  get('topology-id').textContent = view.snapshot_id.slice(0, 12);
  get('draft-name').textContent = view.plan.name;
  get('span-count').textContent = `${view.snapshot.sites.length} 个站点 · ${view.snapshot.spans.length} 条有向线路`;
  get('edit').disabled = get('seal').disabled = Boolean(archiveId);
  drawGrowthBar();
  drawSummary(view.result, curveIndex);
  draw();
  status(archiveId ? `回看档案 ${archiveId.slice(0, 12)}` : '预演已完成');
}

async function rehearse(anchor, plan) {
  const result = await request('rehearse', {snapshot_id: anchor.id, plan});
  load({...result, snapshot: anchor.snapshot});
}

new ResizeObserver(drawMap).observe(get('map'));
document.querySelectorAll('[data-mode]').forEach(button => {
  button.onclick = () => {
    if (!view) return;
    mode = button.dataset.mode;
    document.querySelectorAll('[data-mode]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    draw();
  };
});
get('jump-exhaust').onclick = () => {
  if (!hasCurves(view.result)) return;
  const hit = activeCurve(view.result, curveIndex).first_exhaustion;
  if (!hit) return;
  const index = resultRows().findIndex(row => row.start === hit.minute);
  if (index >= 0) {
    segment = index;
    const first = hit.spans[0];
    selected = (first.carried[0] || first.blocked[0]);
    draw();
    status(`已跳到首个容量耗尽分钟 ${hit.minute}`);
  }
};
get('probe-form').onsubmit = async event => {
  event.preventDefault();
  const minute = Number(get('probe-minute').value);
  const profile = activeCurve(view.result, curveIndex).id;
  try {
    const payload = archiveId
      ? {archive_id: archiveId, profile, minute}
      : {snapshot_id: view.snapshot_id, plan: view.plan, profile, minute};
    const evidence = await runProbe(payload);
    const rows = resultRows();
    const index = rows.findIndex(row => row.start <= minute && minute < row.end);
    if (index >= 0) {
      segment = index;
      selected = evidence.rehearsal.tickets[0]?.id;
      draw();
    }
    const detail = evidence.rehearsal.tickets
      .map(ticket => `${ticket.id} · ${ticket.status === 'blocked' ? '阻断' : '承载'} · ${originText(ticket.origin)}`)
      .join('\n');
    status(`第 ${minute} 分钟取证（${evidence.profile.name}）：\n${detail || '该分钟没有在线业务'}`);
  } catch (failure) {
    status(failure.message, true);
  }
};
get('edit').onclick = () => {
  get('plan-text').value = JSON.stringify(view.plan, null, 2);
  get('plan-error').textContent = '';
  get('editor').showModal();
};
get('plan-form').onsubmit = async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  get('plan-error').textContent = '';
  try {
    await rehearse({id: view.snapshot_id, snapshot: view.snapshot}, JSON.parse(get('plan-text').value));
    get('editor').close();
  } catch (failure) {
    get('plan-error').textContent = failure.message;
  } finally { button.disabled = false; }
};
get('seal').onclick = async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const {id} = await request('archive', {snapshot_id: view.snapshot_id, plan: view.plan});
    status(`已封存 ${id.slice(0, 12)}`);
  } catch (failure) { status(failure.message, true); }
  finally { button.disabled = false; }
};
get('inventory').onclick = () => showLibrary(view?.snapshot_id, entry =>
  rehearse(entry, {name: '空白检修草案', window:{start:0, end:120}, orders:[], bindings:[], profiles:[]}));
get('records').onclick = () => showArchive(state => load(state, state.id));
get('growth-example').onclick = async () => {
  try {
    const example = await request('growth-example');
    const entry = await request('topologies', example.snapshot);
    await rehearse(entry, example.plan);
  } catch (failure) { status(failure.message, true); }
};

try {
  const example = await request('example');
  const entry = await request('topologies', example.snapshot);
  await rehearse(entry, example.plan);
} catch (failure) { status(failure.message, true); }
