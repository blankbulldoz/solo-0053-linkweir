import {el, get, request} from './api.js';
import {showLibrary, showArchive} from './library.js';
import {drawSummary, drawSupport, drawTickets, table} from './readout.js';
import {drawTimeline} from './timeline.js';
import {paint} from './topology.js';

let view;
let segment = 0;
let mode = 'rehearsal';
let selected;

function status(text, error = false) {
  get('status').textContent = text;
  get('status').toggleAttribute('data-error', error);
}

function leaseMeta(slice) {
  const active = new Set(slice.leases);
  return new Map(view.result.leases
    .filter(lease => active.has(lease.id))
    .map(lease => [lease.id, {source: lease.source, target: lease.target}]));
}

function drawMap() {
  if (!view) return;
  const slice = view.result.slices[segment][mode];
  const path = slice.tickets.find(ticket => ticket.id === selected)?.path ?? [];
  paint(get('map'), view.snapshot, slice.links, path, mode === 'rehearsal' ? leaseMeta(slice) : new Map());
}

function drawLeases() {
  const dependencies = view.result.summary.lease_dependencies ?? {};
  const rows = Object.entries(dependencies).flatMap(([ticketId, entries]) =>
    entries.map(entry => [ticketId, entry.lease,
      entry.intervals.map(span => `${span.start}–${span.end}`).join('、')]));
  const windows = view.result.leases.map(lease =>
    [lease.id, `${lease.source} → ${lease.target}`, `${lease.start}–${lease.end}`, `${lease.capacity} Mbps · ${lease.delay} ms`]);
  get('lease-windows').replaceChildren(table(['租线', '方向', '生效区间（半开）', '容量 / 时延'], windows));
  get('lease-deps').replaceChildren(rows.length
    ? table(['承载票', '依赖租线', '连续租用区间'], rows)
    : el('p', '本草案没有业务依赖短租中继。'));
}

function draw() {
  const row = view.result.slices[segment];
  const slice = row[mode];
  if (!slice.tickets.some(ticket => ticket.id === selected)) selected = slice.tickets[0]?.id;
  drawTimeline(view.result.slices, segment, mode, index => { segment = index; draw(); });
  drawTickets(view.snapshot, slice, selected, id => { selected = id; draw(); });
  drawSupport(slice, mode === 'baseline' ? row.baseline_risks : row.risks, new Map(view.plan.orders.map(order => [order.id, order.name])));
  drawLeases();
  const change = mode === 'rehearsal' && row.changes.find(item => item.id === selected);
  if (change) {
    const labels = {lost:'较维护前新增阻断', restored:'较维护前恢复', rerouted:'较维护前改道', changed_blocker:'较维护前阻断条件变化', leased:'较维护前启用短租中继改道'};
    const note = document.createElement('p');
    note.textContent = labels[change.kind] + (change.before.length ? ` · 原路径 ${change.before.join(' → ')}` : '');
    get('detail').append(note);
  }
  drawMap();
}

function load(state, archiveId) {
  view = state;
  mode = 'rehearsal';
  document.querySelectorAll('[data-mode]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.mode === mode)));
  const firstBlocked = view.result.slices.findIndex(row => row.changes.some(change => change.kind === 'lost'));
  segment = Math.max(0, firstBlocked);
  selected = undefined;
  get('network').textContent = view.snapshot.name;
  get('topology-id').textContent = view.snapshot_id.slice(0, 12);
  get('draft-name').textContent = view.plan.name;
  get('span-count').textContent = `${view.snapshot.sites.length} 个站点 · ${view.snapshot.spans.length} 条有向线路`;
  get('edit').disabled = get('seal').disabled = Boolean(archiveId);
  drawSummary(view.result);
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
  rehearse(entry, {name: '空白检修草案', window:{start:0, end:120}, orders:[], leases:[], bindings:[]}));
get('records').onclick = () => showArchive(state => load(state, state.id));

try {
  const example = await request('example');
  const entry = await request('topologies', example.snapshot);
  await rehearse(entry, example.plan);
} catch (failure) { status(failure.message, true); }
