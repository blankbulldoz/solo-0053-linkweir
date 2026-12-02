import {get, request} from './api.js';
import {drawCampaign} from './campaign.js';
import {showLibrary, showArchive} from './library.js';
import {drawSummary, drawSupport, drawTickets} from './readout.js';
import {drawTimeline} from './timeline.js';
import {paint} from './topology.js';

let view;
let segment = 0;
let mode = 'rehearsal';
let selected;
let campaign;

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
  drawTickets(view.snapshot, slice, selected, id => { selected = id; draw(); });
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

function load(state, archiveId) {
  const sampleCampaign = view?.sampleCampaign;
  view = {...state, sampleCampaign};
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

async function runCampaign(draft) {
  if (!view) return;
  status('正在排程…');
  try {
    const state = await request('schedule', {snapshot_id: view.snapshot_id, campaign: draft});
    campaign = state.planned ? state : null;
    drawCampaign(state);
    status(state.planned ? '排程已完成' : '排程无解，请查看待复查约束', !state.planned);
    return true;
  } catch (failure) { status(failure.message, true); throw failure; }
}

get('schedule-run').onclick = () => {
  if (!view) return;
  const seed = campaign?.campaign ?? view.sampleCampaign;
  get('campaign-text').value = JSON.stringify(seed ?? {
    name: '空白检修排程', gap: 30, cycles: [], jobs: [],
  }, null, 2);
  get('campaign-error').textContent = '';
  get('campaign').showModal();
};
get('campaign-form').onsubmit = async event => {
  event.preventDefault();
  try {
    await runCampaign(JSON.parse(get('campaign-text').value));
    get('campaign').close();
  } catch (failure) { get('campaign-error').textContent = failure.message; }
};

async function sample() {
  const example = await request('example');
  const entry = await request('topologies', example.snapshot);
  await rehearse(entry, example.plan);
  view.sampleCampaign = example.campaign;
  if (example.campaign) await runCampaign(example.campaign);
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
get('inventory').onclick = () => showLibrary(view?.snapshot_id, async entry => {
  view = {...(view ?? {}), snapshot: entry.snapshot, snapshot_id: entry.id, sampleCampaign: undefined};
  await rehearse(entry, {name: '空白检修草案', window:{start:0, end:320}, orders:[], bindings:[]});
});
get('records').onclick = () => showArchive(state => load(state, state.id));

sample().catch(failure => status(failure.message, true));
