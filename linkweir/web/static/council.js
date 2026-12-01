import {el, get, request} from './api.js';
import {table} from './readout.js';

const SIDE = {base: '祖先', left: '甲班', right: '乙班', both: '两班', merged: '合并后'};
const STATE = {same: '两班一致', auto: '自动采纳', merged: '字段合并', conflict: '冲突'};
const KIND = {name: '草案名称', window: '观察期', order: '检修作业', binding: '固定路径'};
const FIELD = {name: '名称', span: '线路', cap: '限额 (Mbps)', start: '开始', end: '结束'};
const DETAIL = {
  value: '两班取值不同', 'add-add': '两班各自新增了同名作业',
  'delete-edit': '甲班删除该作业，乙班修改了该作业', 'edit-delete': '甲班修改该作业，乙班删除了该作业',
  fields: '同一字段被两班改成不同值',
};
const ORDER_FIELDS = ['name', 'span', 'cap', 'start', 'end'];

const itemLabel = item =>
  item.kind === 'order' ? `检修作业 ${item.key.slice(6)}` :
  item.kind === 'binding' ? `固定路径 ${item.key.slice(8)}` : KIND[item.kind];

function valueText(kind, value) {
  if (value == null) return '（无）';
  if (kind === 'order') return `${value.name} · ${value.span} · [${value.start}, ${value.end}) · 限额 ${value.cap}`;
  if (kind === 'binding') return value.path.join(' → ');
  if (kind === 'window') return `[${value.start}, ${value.end})`;
  return String(value);
}

function valueTable(item) {
  if (item.kind === 'order') {
    const cell = (order, field) => order ? String(order[field]) : '（无）';
    const take = field => item.proposal ? `${item.proposal[field]}（${SIDE[item.origins[field]]}）` :
      item.state === 'conflict' ? '—' : '（不保留）';
    return table(['字段', '祖先', '甲班', '乙班', '提议采纳'],
      ORDER_FIELDS.map(field => [FIELD[field], cell(item.base, field), cell(item.left, field),
        cell(item.right, field), take(field)]));
  }
  const proposal = item.proposal == null ? (item.state === 'conflict' ? '—' : '（不保留）') :
    `${valueText(item.kind, item.proposal)}（${SIDE[item.origins.value]}）`;
  return table(['', '祖先', '甲班', '乙班', '提议采纳'],
    [[KIND[item.kind], valueText(item.kind, item.base), valueText(item.kind, item.left),
      valueText(item.kind, item.right), proposal]]);
}

function choiceGroup(item, impacts, choices, onchange) {
  const group = el('div', undefined, 'council-choices');
  for (const side of ['left', 'right', 'base']) {
    const label = el('label');
    const radio = document.createElement('input');
    radio.type = 'radio';
    radio.name = item.key;
    radio.value = side;
    radio.onchange = () => { choices.set(item.key, side); onchange(); };
    label.append(radio, document.createTextNode(`${SIDE[side]}版本：${valueText(item.kind, item[side])}`));
    group.append(label);
    for (const entry of impacts[side] ?? []) {
      group.append(el('p', `↳ 取${SIDE[side]}版本后：${entry.reason}`, 'council-impact'));
    }
  }
  return group;
}

function overrideSelect(item, choices, onchange) {
  const select = document.createElement('select');
  const options = [['', `采纳提议：${valueText(item.kind, item.proposal)}`],
    ['left', `改取甲班版本：${valueText(item.kind, item.left)}`],
    ['right', `改取乙班版本：${valueText(item.kind, item.right)}`],
    ['base', `改取祖先版本：${valueText(item.kind, item.base)}`]];
  for (const [value, label] of options) {
    const option = el('option', label);
    option.value = value;
    select.append(option);
  }
  select.onchange = () => {
    if (select.value) choices.set(item.key, select.value);
    else choices.delete(item.key);
    onchange();
  };
  return select;
}

function itemCard(item, impacts, choices, onchange) {
  const card = el('div', undefined, 'council-item');
  const head = el('div', undefined, 'council-item-head');
  head.append(el('strong', itemLabel(item)),
    el('span', STATE[item.state] + (item.source ? ` · 来自${SIDE[item.source]}` : ''), `badge ${item.state}`));
  card.append(head);
  if (item.detail) {
    const extra = item.conflicted?.length ? `：${item.conflicted.map(field => FIELD[field]).join('、')}` : '';
    card.append(el('p', DETAIL[item.detail] + extra, 'council-note'));
  }
  card.append(valueTable(item));
  card.append(item.state === 'conflict' ? choiceGroup(item, impacts, choices, onchange)
                                        : overrideSelect(item, choices, onchange));
  return card;
}

function renderDeliberation(root, deliberation, choices, onchange) {
  const items = deliberation.items;
  const count = state => items.filter(item => item.state === state).length;
  root.append(el('p', `共 ${items.length} 项：冲突 ${count('conflict')} · 字段合并 ${count('merged')} · ` +
    `自动采纳 ${count('auto')} · 两班一致 ${count('same')}`));
  for (const problem of deliberation.problems) root.append(el('p', problem, 'council-impact'));
  for (const item of items.filter(row => row.state !== 'same')) {
    root.append(itemCard(item, deliberation.impacts[item.key] ?? {}, choices, onchange));
  }
  if (deliberation.review.length) {
    const section = el('div', undefined, 'council-review');
    section.append(el('h3', '合并后才出现的承载组合（确认前必看）'));
    for (const entry of deliberation.review) section.append(el('p', entry.reason));
    root.append(section);
  }
}

export async function showCouncil(onSealed) {
  const dialog = get('council');
  const error = get('council-error');
  const report = get('council-report');
  const seal = get('council-seal');
  const selects = ['council-base', 'council-left', 'council-right'].map(get);
  error.textContent = '';
  report.replaceChildren();
  seal.disabled = true;
  let session = null;
  dialog.showModal();
  for (const select of selects) {
    select.replaceChildren(Object.assign(el('option', '请选择档案'), {value: ''}));
  }
  try {
    const {ids} = await request('archive');
    for (const id of ids) {
      const record = await request(`archive/${id}`);
      for (const select of selects) {
        select.append(Object.assign(el('option', `${id.slice(0, 12)} · ${record.plan.name}`), {value: id}));
      }
    }
    if (!ids.length) error.textContent = '暂无档案。请先让两班各自封存预演。';
  } catch (failure) { error.textContent = failure.message; }
  get('council-run').onclick = async () => {
    error.textContent = '';
    report.replaceChildren();
    seal.disabled = true;
    session = null;
    const [base, left, right] = selects.map(select => select.value);
    if (new Set([base, left, right]).size !== 3) {
      error.textContent = '请为祖先、甲班、乙班各选一份不同的档案';
      return;
    }
    try {
      const deliberation = await request('council', {base, left, right});
      const choices = new Map();
      const refresh = () => {
        seal.disabled = !deliberation.items.every(item => item.state !== 'conflict' || choices.has(item.key));
      };
      renderDeliberation(report, deliberation, choices, refresh);
      session = {ids: {base, left, right}, choices};
      refresh();
    } catch (failure) { error.textContent = failure.message; }
  };
  seal.onclick = async () => {
    if (!session) return;
    error.textContent = '';
    seal.disabled = true;
    try {
      const sealed = await request('council/seal', {...session.ids, choices: Object.fromEntries(session.choices)});
      dialog.close();
      await onSealed(sealed.id);
    } catch (failure) {
      error.textContent = failure.message;
      seal.disabled = false;
    }
  };
}

function originsText(fields) {
  const changed = Object.entries(fields).filter(([, origin]) => origin !== 'base');
  const parts = changed.map(([field, origin]) => `${FIELD[field]}←${SIDE[origin]}`);
  if (changed.length < Object.keys(fields).length) parts.push('其余←祖先');
  return parts.join('，');
}

export function drawMerge(merge) {
  const rows = merge.items.filter(item => item.state !== 'same' || item.choice).map(item => {
    const how = item.choice ? `值班员取${SIDE[item.choice]}` :
      item.state === 'auto' ? `自动采纳${SIDE[item.source]}` : STATE[item.state];
    const detail = item.removed ? `不保留该作业（${SIDE[item.source]}决定）` :
      item.fields ? originsText(item.fields) : `取值来自${SIDE[item.source]}`;
    return [itemLabel(item), how, detail];
  });
  const info = get('merge-info');
  info.replaceChildren(table(['合议项', '处置', '字段来源'], rows));
  if (merge.review.length) {
    info.append(el('h3', '仍需复核的承载组合'));
    for (const entry of merge.review) info.append(el('p', entry.reason, 'council-impact'));
  }
}
