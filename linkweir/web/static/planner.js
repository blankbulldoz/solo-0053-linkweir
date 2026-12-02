import {el, get, request} from './api.js';
import {table} from './readout.js';

const DEFAULT_CHAIN = {
  steps: [{span: 'ei', cap: 102, minutes: 6}, {span: 'se', cap: 0, minutes: 10}],
  gaps: [8],
};

function render(view, outcome) {
  const rows = [
    ['最早不丢金级', `${outcome.earliest.start} 分钟`, outcome.earliest.gold, outcome.earliest.rerouted, outcome.earliest.blocked],
    ['等待内改道最少', `${outcome.wait_limited.start} 分钟`, outcome.wait_limited.gold, outcome.wait_limited.rerouted, outcome.wait_limited.blocked],
  ];
  const cards = el('div', undefined, 'summary');
  for (const [label, start, gold, rerouted, blocked] of rows) {
    const card = el('div', undefined, 'metric');
    card.append(el('strong', start), el('span', `${label} · 金级 ${gold} · 改道 ${rerouted} · 阻断 ${blocked}`));
    cards.append(card);
  }
  const notes = [];
  notes.push(el('p', `作业链 ${outcome.length} 分钟，可选 ${outcome.range.start}–${outcome.range.end}，等待上限 ${outcome.wait} 分钟。断裂线段 ${outcome.pieces} 段，切片重放 ${outcome.replays} 次。`));
  for (const row of view.explain) {
    if (!row.neighbours) continue;
    notes.push(el('h3', `选中起点 ${row.start} 分钟`));
    const crossings = row.crossings.map(item => `第 ${item.step} 步 ${item.span} 覆盖 ${item.minute} 分钟起的 ${item.object}`);
    notes.push(el('p', crossings.length ? `跨过的业务起点：${crossings.join('；')}` : '该起点没有跨过业务起点。'));
    const lines = row.neighbours.map(item => {
      const events = item.events.map(event => `${event.step ? `第 ${event.step} 步${event.edge === 'start' ? '起' : '止'}` : '起点'} ${event.minute} 分钟对上 ${event.object}`);
      const delta = item.delta_rerouted > 0 ? `改道多 ${item.delta_rerouted}` : `改道少 ${-item.delta_rerouted}`;
      return `${item.start} 分钟：${delta} 需求分钟，金级差 ${item.delta_gold}、阻断差 ${item.delta_blocked}${events.length ? `；${events.join('；')}` : ''}`;
    });
    notes.push(el('p', `邻居对照：${lines.join('。')}`));
    if (row.windows.length) {
      const rows = row.windows.slice(0, 12).map(window => [
        `${window.start}–${window.end}`,
        window.changes.map(change => `${change.id} ${change.kind === 'blocked' ? '阻断' : '改道'} ${change.before.join('→')}${change.after.length ? ` / ${change.after.join('→')}` : ''}`).join('；'),
      ]);
      notes.push(table(['时段', '变化'], rows));
    }
  }
  get('planner-result').replaceChildren(cards, ...notes);
}

export function showPlanner(view) {
  const dialog = get('planner');
  const error = get('planner-error');
  const result = get('planner-result');
  error.textContent = '';
  result.replaceChildren();
  if (!get('chain-text').value) get('chain-text').value = JSON.stringify(DEFAULT_CHAIN, null, 2);
  dialog.showModal();
  get('plan-starts').onclick = async () => {
    error.textContent = '';
    result.replaceChildren();
    let chain;
    try { chain = JSON.parse(get('chain-text').value); } catch (failure) { error.textContent = '作业链不是有效 JSON'; return; }
    try {
      const response = await request('starts', {snapshot_id: view.snapshot_id, plan: view.plan, chain});
      render(view, response.result);
    } catch (failure) { error.textContent = failure.message; }
  };
}
