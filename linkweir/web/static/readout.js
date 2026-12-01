import {el, get} from './api.js';

const reason = {unreachable:'无可达线路', latency:'超出时延预算', capacity:'剩余容量不足',
  fixed_latency:'固定路径超时延', fixed_capacity:'固定路径容量不足', split_capacity:'两片均无法签出'};
const tier = {gold:'金级', silver:'银级', bulk:'批量'};

export function drawTickets(snapshot, slice, selected, choose) {
  const demands = new Map(snapshot.demands.map(demand => [demand.id, demand]));
  const blocked = slice.tickets.filter(ticket => ticket.status === 'blocked').length;
  get('traffic-count').textContent = `${slice.tickets.length - blocked} 项承载 / ${blocked} 项阻断`;
  get('tickets').replaceChildren(...slice.tickets.map(ticket => {
    const button = el('button', undefined, 'ticket');
    button.type = 'button';
    button.setAttribute('aria-pressed', String(ticket.id === selected));
    const split = ticket.kind === 'split';
    const rateText = split ? `双路径 ${ticket.slices?.join(' + ') ?? ticket.rate} / ${ticket.rate} Mbps`
      : `${ticket.rate} Mbps`;
    button.append(el('strong', demands.get(ticket.id).name),
      el('span', ticket.status === 'blocked' ? '阻断' : '已承载', `tag ${ticket.status}`),
      el('small', `${tier[ticket.tier]} · ${rateText}${ticket.fixed ? ' · 固定' : ''}${split ? ' · 双载' : ''}`),
      el('small', ticket.delay == null ? '—' : `${ticket.delay} ms`, 'mono'));
    button.onclick = () => { choose(ticket.id); get('tickets').querySelector('[aria-pressed=true]')?.focus(); };
    return button;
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
  if (ticket.status === 'routed' && ticket.kind === 'split') {
    detail.push(...drawSplit(ticket, demand));
  } else if (ticket.status === 'routed') {
    detail.push(el('p', `${ticket.delay} / ${demand.limit} ms · 核算当时最小余量 ${ticket.headroom} Mbps`), el('code', ticket.path.join(' → ')));
  } else {
    detail.push(el('p', `${reason[ticket.reason] ?? ticket.reason} · 时延上限 ${demand.limit} ms`));
    if (ticket.kind === 'split') detail.push(...drawBlockedSplit(ticket));
    else if (ticket.candidate.length) detail.push(el('code', `候选 ${ticket.candidate.join(' → ')}`));
    if (ticket.limiters.length) detail.push(el('p', `限额线路 ${ticket.limiters.join('、')}`));
  }
  target.replaceChildren(...detail);
}

function drawSplit(ticket, demand) {
  const nodes = [el('p', `两片合计 ${ticket.rate} Mbps · 每片下限 ${ticket.split.min_slice} Mbps · 最大时延 ${ticket.delay} / ${demand.limit} ms`)];
  ticket.paths.forEach((path, index) => {
    nodes.push(el('code', `第 ${index + 1} 片 ${ticket.slices[index]} Mbps · 时延 ${ticket.chosen[index === 0 ? 'delay1' : 'delay2']} ms · ${path.join(' → ')}`));
  });
  nodes.push(el('p', `核算当时最小余量 ${ticket.headroom} Mbps`));
  const policy = ticket.split.policy;
  const rule = policy.policy === 'reserve'
    ? `选择规则：尽量保留线路 ${policy.reserve_span} 的余量，其次两片均衡`
    : '选择规则：两片尽量均衡，同分时按总时延与线路序列排序';
  nodes.push(el('p', rule));
  const feasible = ticket.split.pairs.filter(pair => pair.feasible);
  if (feasible.length > 1) nodes.push(el('p', `共评估 ${ticket.split.pairs.length} 个路径对，${feasible.length} 个可分；当前分法按规则唯一确定`));
  return nodes;
}

function drawBlockedSplit(ticket) {
  const nodes = [];
  const plan = ticket.split;
  if (plan.paths.length) {
    nodes.push(el('p', `时延预算内候选路径 ${plan.paths.length} 条、路径对 ${plan.pairs.length} 个，均无法满足每片下限 ${plan.min_slice} Mbps`));
    for (const pair of plan.pairs) {
      nodes.push(el('code', `${pair.path1.join(' → ')} ＋ ${pair.path2.join(' → ')} · ${pair.feasible ? `可行区间 ${pair.low}–${pair.high}` : '容量不足'}`));
    }
  } else {
    nodes.push(el('p', '时延预算内没有可达路径'));
  }
  return nodes;
}

export function table(headers, rows) {
  const table = el('table');
  const head = table.createTHead().insertRow();
  for (const header of headers) head.append(el('th', header));
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    tr.append(...row.map(value => el('td', value)));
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
