import {el, get} from './api.js';

const reason = {unreachable:'无可达线路', latency:'超出时延预算', capacity:'剩余容量不足',
  fixed_latency:'固定路径超时延', fixed_capacity:'固定路径容量不足'};
const tier = {gold:'金级', silver:'银级', bulk:'批量'};

export function drawTickets(snapshot, slice, selected, choose, onWithdraw) {
  const demands = new Map(snapshot.demands.map(demand => [demand.id, demand]));
  const blocked = slice.tickets.filter(ticket => ticket.status === 'blocked').length;
  get('traffic-count').textContent = `${slice.tickets.length - blocked} 项承载 / ${blocked} 项阻断`;
  get('tickets').replaceChildren(...slice.tickets.map(ticket => {
    const card = el('div', undefined, 'ticket');
    card.setAttribute('role', 'button');
    card.tabIndex = 0;
    card.setAttribute('aria-pressed', String(ticket.id === selected));
    card.setAttribute('aria-label', `${demands.get(ticket.id).name}，${ticket.status === 'blocked' ? '阻断' : '已承载'}`);
    const main = el('div', undefined, 'ticket-main');
    main.append(el('strong', demands.get(ticket.id).name),
      el('small', `${tier[ticket.tier]} · ${ticket.rate} Mbps${ticket.fixed ? ' · 固定' : ''}`),
      el('small', ticket.delay == null ? '—' : `${ticket.delay} ms`, 'mono'));
    const side = el('div', undefined, 'ticket-side');
    side.append(el('span', ticket.status === 'blocked' ? '阻断' : '已承载', `tag ${ticket.status}`));
    if (ticket.status === 'blocked' && typeof onWithdraw === 'function') {
      const trial = el('button', '撤单试算', 'ticket-withdraw');
      trial.type = 'button';
      trial.setAttribute('aria-label', `对阻断票 ${ticket.id} 发起撤单试算`);
      trial.addEventListener('click', event => {
        event.stopPropagation();
        onWithdraw(ticket.id);
      });
      side.append(trial);
    }
    card.append(main, side);
    const activate = () => {
      choose(ticket.id);
      card.focus();
    };
    card.addEventListener('click', activate);
    card.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        activate();
      }
    });
    return card;
  }));
  const ticket = slice.tickets.find(t => t.id === selected);
  const target = get('detail');
  if (!ticket) {
    target.replaceChildren(el('p', '该时段没有生效需求'));
    return;
  }
  const demand = demands.get(selected);
  const site = id => snapshot.sites.find(s => s.id === id).name;
  const detail = [el('h3', `${site(demand.source)} → ${site(demand.target)}`)];
  if (ticket.status === 'routed') {
    detail.push(el('p', `${ticket.delay} / ${demand.limit} ms · 核算当时最小余量 ${ticket.headroom} Mbps`), el('code', ticket.path.join(' → ')));
  } else {
    detail.push(el('p', `${reason[ticket.reason]} · 时延上限 ${demand.limit} ms`));
    if (ticket.candidate.length) detail.push(el('code', `候选 ${ticket.candidate.join(' → ')}`));
    if (ticket.limiters.length) detail.push(el('p', `限额线路 ${ticket.limiters.join('、')}`));
  }
  target.replaceChildren(...detail);
}

export function table(headers, rows) {
  const table = el('table');
  const head = table.createTHead().insertRow();
  for (const header of headers) head.append(el('th', header));
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const value of row) {
      const cell = tr.insertCell();
      if (value && typeof value === 'object' && value.nodeType) cell.append(value);
      else cell.textContent = value == null ? '' : String(value);
    }
  }
  return table;
}

export function drawSupport(slice, risks, names) {
  get('link-list').replaceChildren(table(['有向线路', '占用 / 限额 (Mbps)', '检修作业'],
    Object.entries(slice.links).map(([id, row]) => [id, `${row.used} / ${row.cap}`, row.orders.map(name => names.get(name)).join('、') || '—'])));
  get('risk-list').replaceChildren(table(['风险组', '共同风险线路', '可用线路', '已承载需求'],
    risks.map(row => [row.id, row.spans.join('、'), row.available.join('、') || '—', row.crossing.join('、') || '—'])));
}

export function drawSummary(result) {
  const items = [['时段', result.slices.length], ['承载需求分钟', result.summary.minutes.routed ?? 0],
    ['阻断需求分钟', result.summary.minutes.blocked ?? 0], ['改道需求分钟', result.summary.changes.rerouted ?? 0]];
  get('summary').replaceChildren(...items.map(([label, count]) => {
    const item = el('div', undefined, 'metric');
    item.append(el('strong', count), el('span', label));
    return item;
  }));
}
