import {get, request} from './api.js';
import {showLibrary, showArchive} from './library.js';
import {drawSummary, drawSupport, drawTickets} from './readout.js';
import {drawTimeline} from './timeline.js';
import {paint} from './topology.js';
import {openWithdraw} from './withdraw.js';

let view;
let segment = 0;
let mode = 'rehearsal';
let selected;

function status(text, error = false) {
  get('status').textContent = text;
  get('status').toggleAttribute('data-error', error);
}

function drawMap() {
  if (!view) return;
  const slice = view.result.slices[segment][mode];
  const path = slice.tickets.find(ticket => ticket.id === selected)?.path ?? [];
  paint(get('map'), view.snapshot, slice.links, path);
}

function draw() {
  const row = view.result.slices[segment];
  const slice = row[mode];
  if (!slice.tickets.some(ticket => ticket.id === selected)) selected = slice.tickets[0]?.id;
  drawTimeline(view.result.slices, segment, mode, index => { segment = index; draw(); });
  drawTickets(view.snapshot, slice, selected, id => { selected = id; draw(); }, openTicketWithdraw);
  drawSupport(slice, mode === 'baseline' ? row.baseline_risks : row.risks, new Map(view.plan.orders.map(order => [order.id, order.name])));
  const change = mode === 'rehearsal' && row.changes.find(item => item.id === selected);
  if (change) {
    const labels = {lost:'较维护前新增阻断', restored:'较维护前恢复', rerouted:'较维护前改道', changed_blocker:'较维护前阻断条件变化'};
    const note = document.createElement('p');
    note.textContent = labels[change.kind] + (change.before.length ? ` · 原路径 ${change.before.join(' → ')}` : '');
    get('detail').append(note);
  }
  drawMap();
}

function load(state, archiveId, focus) {
  view = state;
  mode = 'rehearsal';
  document.querySelectorAll('[data-mode]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.mode === mode)));
  const firstBlocked = view.result.slices.findIndex(row => row.changes.some(change => change.kind === 'lost'));
  segment = Math.max(0, firstBlocked);
  selected = undefined;
  if (focus && Number.isInteger(focus.minute)) {
    const index = view.result.slices.findIndex(row => row.start <= focus.minute && focus.minute < row.end);
    if (index >= 0) segment = index;
  }
  if (focus && focus.demand) selected = focus.demand;
  get('network').textContent = view.snapshot.name;
  get('topology-id').textContent = view.snapshot_id.slice(0, 12);
  get('draft-name').textContent = view.plan.name;
  get('span-count').textContent = `${view.snapshot.sites.length} 个站点 · ${view.snapshot.spans.length} 条有向线路`;
  get('edit').disabled = get('seal').disabled = Boolean(archiveId);
  drawSummary(view.result);
  draw();
  status(archiveId ? `回看档案 ${archiveId.slice(0, 12)}` : '预演已完成');
}

async function rehearse(anchor, plan, focus) {
  const result = await request('rehearse', {snapshot_id: anchor.id, plan});
  load({...result, snapshot: anchor.snapshot}, undefined, focus);
}

function activeOrdersOf(row) {
  const activeIds = new Set(Object.values(row.rehearsal.links).flatMap(link => link.orders));
  // 保持草案规范化顺序（与服务端枚举顺序一致），而不是线路字典顺序。
  return view.plan.orders
    .filter(order => activeIds.has(order.id))
    .map(order => ({
      id: order.id, name: order.name, span: order.span, cap: order.cap, start: order.start, end: order.end,
    }));
}

function openTicketWithdraw(ticketId) {
  if (!view) return;
  const row = view.result.slices[segment];
  if (!row) return;
  selected = ticketId;
  draw();
  openWithdraw({
    view,
    segmentStart: row.start,
    segmentLabel: `观察时轴第 ${row.start}–${row.end} 分钟段`,
    ticketId,
    activeOrders: activeOrdersOf(row),
    onApplySet: applyWithdrawalSet,
  });
}

async function applyWithdrawalSet(withdrawn) {
  const drop = new Set(withdrawn);
  const minute = view.result.slices[segment]?.start ?? 0;
  const demand = selected;
  const plan = {...view.plan, orders: view.plan.orders.filter(order => !drop.has(order.id))};
  get('withdraw').close();
  status(`已按试算集合撤回 ${withdrawn.join('、')}，正在全窗重演…`);
  try {
    await rehearse({id: view.snapshot_id, snapshot: view.snapshot}, plan, {minute, demand});
    status(`已按集合 ${withdrawn.join('、')} 撤单并重演；可在时轴逐段核对`);
  } catch (failure) {
    status(failure.message, true);
  }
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
  rehearse(entry, {name: '空白检修草案', window:{start:0, end:120}, orders:[], bindings:[]}));
get('records').onclick = () => showArchive(state => load(state, state.id));
get('load-withdraw-case').onclick = async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const example = await request('example/strait-withdraw');
    const entry = await request('topologies', example.snapshot);
    await rehearse(entry, example.plan);
    const demo = example.withdraw_demo;
    if (demo && Number.isInteger(demo.segment_start)) {
      const index = view.result.slices.findIndex(row => row.start === demo.segment_start);
      if (index >= 0) {
        segment = index;
        selected = demo.demand_id;
        draw();
      }
      openTicketWithdraw(demo.demand_id);
      status('已载入鹭峡撤单试算改例：fn-a 双限、南岸维护与高等级改道陷阱，试算已打开');
    } else {
      status('已载入鹭峡撤单试算改例；在阻断票上点击「撤单试算」');
    }
  } catch (failure) {
    status(failure.message, true);
  } finally {
    button.disabled = false;
  }
};

try {
  const example = await request('example');
  const entry = await request('topologies', example.snapshot);
  await rehearse(entry, example.plan);
} catch (failure) { status(failure.message, true); }
