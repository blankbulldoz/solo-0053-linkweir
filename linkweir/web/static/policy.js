import {el, get, request} from './api.js';

const ZONE_COLORS = {north: '#356b8f', center: '#7a6234', south: '#3f7d5b'};
const ZONE_FILL = {north: 'rgba(53,107,143,.10)', center: 'rgba(122,98,52,.10)', south: 'rgba(63,125,91,.12)'};
let current = null;

function table(headers, rows) {
  if (!rows.length) return el('p', '无记录。', 'empty');
  const node = el('table');
  const head = el('thead');
  const headRow = el('tr');
  for (const label of headers) headRow.append(el('th', label));
  head.append(headRow);
  const body = el('tbody');
  for (const row of rows) {
    const tr = el('tr');
    for (const cell of row) {
      const td = el('td');
      if (cell instanceof Node) td.append(cell);
      else td.innerHTML = cell ?? '';
      tr.append(td);
    }
    body.append(tr);
  }
  node.append(head, body);
  return node;
}

function codeList(items) {
  return items.map(item => `<code>${item}</code>`).join(' → ');
}

function routeNode(path, deniedLinks) {
  const wrap = el('div', undefined, 'route-line');
  path.forEach((hop, index) => {
    if (index) wrap.append(el('span', '→', 'arrow'));
    wrap.append(el('span', hop, deniedLinks && deniedLinks.has(hop) ? 'hop bad' : 'hop'));
  });
  return wrap;
}

function drawMap(snapshot, result) {
  const canvas = get('map');
  const rect = canvas.parentElement.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = rect.width * dpr;
  canvas.height = rect.height * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  const W = rect.width, H = rect.height;
  const px = site => ({x: 28 + site.x / 100 * (W - 56), y: 26 + site.y / 100 * (H - 52)});
  const sites = Object.fromEntries(snapshot.sites.map(site => [site.id, site]));

  const zoneBands = {};
  for (const zone of snapshot.zones) {
    const members = snapshot.sites.filter(site => site.zone === zone.id);
    const xs = members.map(site => px(site).x);
    zoneBands[zone.id] = {min: Math.min(...xs) - 34, max: Math.max(...xs) + 34};
  }
  for (const zone of snapshot.zones) {
    const band = zoneBands[zone.id];
    ctx.fillStyle = ZONE_FILL[zone.id] || 'rgba(0,0,0,.06)';
    ctx.fillRect(band.min, 8, band.max - band.min, H - 16);
    ctx.strokeStyle = 'rgba(32,48,46,.18)';
    ctx.setLineDash([5, 5]);
    ctx.strokeRect(band.min, 8, band.max - band.min, H - 16);
    ctx.setLineDash([]);
    ctx.fillStyle = ZONE_COLORS[zone.id] || '#333';
    ctx.font = '600 12px system-ui';
    ctx.fillText(zone.name, band.min + 10, 24);
  }

  const deniedLinks = new Set(result.evidence.rule_blocked_routes.map(item => item.link));
  const detourLinks = new Set();
  for (const detour of result.evidence.policy_detours) detour.policy_path.forEach(id => detourLinks.add(id));

  ctx.lineWidth = 1.6;
  for (const link of snapshot.links) {
    const a = px(sites[link.source]), b = px(sites[link.target]);
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
    const ang = Math.atan2(b.y - a.y, b.x - a.x);
    ctx.strokeStyle = deniedLinks.has(link.id) ? '#ac4639'
      : detourLinks.has(link.id) ? '#a75520' : '#8ba096';
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.stroke();
    const ah = 7;
    ctx.beginPath();
    ctx.moveTo(b.x, b.y);
    ctx.lineTo(b.x - ah * Math.cos(ang - .42), b.y - ah * Math.sin(ang - .42));
    ctx.lineTo(b.x - ah * Math.cos(ang + .42), b.y - ah * Math.sin(ang + .42));
    ctx.closePath();
    ctx.fillStyle = ctx.strokeStyle;
    ctx.fill();
    if (link.crossing) {
      ctx.fillStyle = '#fff';
      ctx.strokeStyle = ctx.strokeStyle;
      ctx.beginPath();
      ctx.arc(mx, my, 3.2, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    ctx.fillStyle = '#536760';
    ctx.font = '10px ui-monospace, monospace';
    ctx.fillText(link.id, mx + 5, my - 4);
  }

  for (const site of snapshot.sites) {
    const p = px(site);
    ctx.beginPath();
    ctx.arc(p.x, p.y, 6, 0, Math.PI * 2);
    ctx.fillStyle = ZONE_COLORS[site.zone] || '#333';
    ctx.fill();
    ctx.strokeStyle = '#fff';
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.fillStyle = '#20302e';
    ctx.font = '650 12px system-ui';
    ctx.fillText(site.name, p.x + 9, p.y + 4);
  }
}

function renderRules(snapshot) {
  const box = get('rules');
  box.replaceChildren();
  for (const rule of snapshot.rules) {
    const card = el('div', undefined, `rule-card ${rule.effect}`);
    const title = el('h3');
    title.append(el('span', rule.name), el('span', rule.effect === 'deny' ? '禁用' : '允许', `tag ${rule.effect}`));
    const meta = el('div', undefined, 'meta');
    const selectorTag = el('span', rule.selector === 'group' ? `组：${rule.name}` : `类别：${rule.name}`,
      rule.selector === 'group' ? 'tag group' : 'tag');
    meta.append(selectorTag,
      el('span', `区界 <code>${rule.boundary}</code>`),
      el('span', `方向 <code>${rule.direction === 'forward' ? '正向' : '反向'}</code>`),
      el('span', `规则 ID <code>${rule.id}</code>`));
    card.append(title, meta);
    box.append(card);
  }
  const defaultNote = el('p', `未命中显式规则的区界穿越按缺省「${snapshot.default === 'deny' ? '禁止' : '允许'}」处理。`, 'hint');
  box.append(defaultNote);

  const groupBox = get('groups');
  groupBox.replaceChildren();
  for (const group of snapshot.groups) {
    const row = el('div', undefined, 'group-row');
    row.innerHTML = `<b>${group.name}</b> <code>${group.id}</code> · 复用类别：${group.members.map(m => `<code>${m}</code>`).join(' ')}`;
    groupBox.append(row);
  }
  if (!snapshot.groups.length) groupBox.append(el('p', '未定义类别组。', 'empty'));
}

function renderTickets(result) {
  const box = get('tickets');
  box.replaceChildren();
  const deniedByDemand = new Map();
  for (const item of result.evidence.rule_blocked_routes) {
    if (!deniedByDemand.has(item.demand)) deniedByDemand.set(item.demand, new Set());
    deniedByDemand.get(item.demand).add(item.link);
  }
  result.tickets.forEach(ticket => {
    const row = el('div', undefined, 'ticket');
    const head = el('div');
    head.append(el('h3', `${ticket.name} `), el('span', `#${ticket.id} · ${ticket.class}`, 'sub'),
      el('div', `速率 ${ticket.rate} Mbps`, 'sub'));

    const base = el('div');
    base.append(el('div', '无规约基线', 'col-label'),
      el('div', ticket.baseline.status === 'routed' ? `已签发 · 时延 ${ticket.baseline.delay}ms · 余量 ${ticket.baseline.headroom}` : `阻断 · ${ticket.baseline.reason}`, 'sub'),
      routeNode(ticket.baseline.path || []));

    const pol = el('div');
    const detoured = ticket.baseline.path && ticket.policy.path &&
      ticket.baseline.status === 'routed' && ticket.policy.status === 'routed' &&
      JSON.stringify(ticket.baseline.path) !== JSON.stringify(ticket.policy.path);
    const pillClass = ticket.policy.status === 'blocked' ? 'blocked' : detoured ? 'detour' : 'routed';
    const pillText = ticket.policy.status === 'blocked' ? '策略阻断' : detoured ? '规则改道' : '策略通过';
    pol.append(el('div', '施加策略', 'col-label'),
      el('div', ticket.policy.status === 'routed' ? `已签发 · 时延 ${ticket.policy.delay}ms · 余量 ${ticket.policy.headroom}` : `阻断 · ${ticket.policy.reason}`, 'sub'),
      routeNode(ticket.policy.path || [], deniedByDemand.get(ticket.id)));

    const pill = el('span', pillText, `pill ${pillClass}`);
    row.append(head, base, pol, pill);
    row.onclick = () => showDetail(ticket, row);
    box.append(row);
  });
}

function showDetail(ticket, row) {
  document.querySelectorAll('.ticket.selected').forEach(node => node.classList.remove('selected'));
  row.classList.add('selected');
  const box = get('detail');
  box.replaceChildren();
  box.classList.add('open');
  box.append(el('h3', `${ticket.name} · 单条路线追溯（策略视角）`));
  const trace = el('div', undefined, 'trace');

  if (ticket.policy.status === 'routed' && ticket.policy.crossing_trace) {
    for (const hop of ticket.policy.crossing_trace) {
      if (hop.decision === 'internal') {
        trace.append(traceRow(hop.link, '区内线路，不触发区界规则', '—', 'allowed'));
        continue;
      }
      const basis = hop.basis;
      const detail = basis.kind === 'rule'
        ? `命中规则 <code>${basis.rule_id}</code> · ${basis.effect === 'allow' ? '放行' : '禁用'}`
        : `缺省效力 <code>${basis.effect === 'allow' ? 'allow' : 'deny'}</code>`;
      trace.append(traceRow(hop.link,
        `${hop.from_zone} → ${hop.to_zone} · 区界 <code>${hop.boundary}</code> · ${hop.direction === 'forward' ? '正向' : '反向'}`,
        detail, hop.allowed ? 'allowed' : 'denied'));
    }
  } else {
    for (const candidate of ticket.policy.candidates) {
      if (candidate.state === 'policy_denied') {
        for (const denial of candidate.denials || []) {
          trace.append(traceRow(denial.link,
            `候选 ${candidate.path.join(' → ')} · 区界 <code>${denial.boundary}</code> ${denial.direction}`,
            `规则 <code>${denial.rule_id}</code> 禁用`, 'denied'));
        }
      } else if (candidate.state === 'capacity') {
        trace.append(traceRow(candidate.path.join(' → '), '候选路线容量不足',
          candidate.limiters.map(lim => `<code>${lim.link}</code> 余 ${lim.remaining} / 需 ${lim.need}`).join('；'), 'denied'));
      } else if (candidate.state === 'latency') {
        trace.append(traceRow(candidate.path.join(' → '), `候选时延 ${candidate.delay}ms 超预算`, '—', 'denied'));
      }
    }
  }
  box.append(trace);
}

function traceRow(first, second, third, tone) {
  const row = el('div', undefined, `trace-row ${tone}`);
  const a = el('code', first);
  const b = el('div');
  b.innerHTML = second;
  const c = el('div');
  c.innerHTML = third;
  row.append(a, b, c);
  return row;
}

function renderEvidence(result) {
  const denied = result.evidence.rule_blocked_routes.map(item => [
    `<code>${item.demand}</code><br><span class="sub">${item.class}</span>`,
    codeList(item.candidate_path),
    `<code>${item.link}</code>`,
    `<code>${item.boundary}</code> · ${item.direction === 'forward' ? '正向' : '反向'}<br>${item.from_zone} → ${item.to_zone}`,
    `<span class="tag deny">${item.rule_id}</span>`,
  ]);
  get('ev-denied').replaceChildren(table(['需求', '被卡候选路线', '卡点线路', '区界方向', '命中规则'], denied));

  const squeeze = result.evidence.margin_squeezes.map(item => [
    `<code>${item.link}</code>${item.crossing ? `<br><span class="sub">${item.crossing.boundary} · ${item.crossing.direction}</span>` : '<br><span class="sub">区内线路</span>'}`,
    `${item.baseline_remaining} → ${item.policy_remaining} Mbps<br>${item.margin_lost < 0 ? `<span class="pos">替换挤出（余量回升 ${-item.margin_lost}）</span>` : `<span class="neg">余量减少 ${item.margin_lost}</span>`}`,
    item.new_consumers.map(c => `<code>${c.demand}</code> +${c.rate}`).join('<br>'),
    item.displaced_consumers.length ? item.displaced_consumers.map(id => `<code>${id}</code>`).join('、') : '—',
    item.squeezed_demands.length ? item.squeezed_demands.map(sq =>
      `<code>${sq.demand}</code> 需 ${sq.limiters[0].need} / 余 ${sq.limiters[0].remaining}`).join('<br>') : '—',
  ]);
  get('ev-squeeze').replaceChildren(table(['线路', '基线→策略余量', '新占用者', '被替换者', '被挤掉需求'], squeeze));

  const reverse = result.evidence.reverse_allowed_crossings.map(item => [
    `<code>${item.demand}</code> · ${item.class}`,
    `<code>${item.link}</code>`,
    `<code>${item.boundary}</code> · <b>${item.direction === 'reverse' ? '反向' : '正向'}</b>`,
    item.basis.kind === 'rule' ? `规则 <code>${item.basis.rule_id}</code> 放行` : '缺省 allow 放行',
    `对照 <code>${item.opposite_denial.rule_id}</code> 在${item.opposite_denial.direction === 'forward' ? '正向' : '反向'}禁用（<code>${item.opposite_denial.demand}</code> 受限）`,
  ]);
  get('ev-reverse').replaceChildren(table(['通行需求', '线路', '实际方向', '放行依据', '同名区界反向禁用对照'], reverse));

  const links = result.links.map(link => [
    `<code>${link.id}</code><br><span class="sub">${link.source}→${link.target}</span>`,
    link.crossing ? `<code>${link.crossing.boundary}</code><br>${link.crossing.direction}` : '区内',
    `${link.capacity}`,
    `${link.baseline.used} / 余 ${link.baseline.remaining}`,
    `${link.policy.used} / 余 ${link.policy.remaining}`,
    link.policy.consumers.map(c => `<code>${c.demand}</code>`).join(' ') || '—',
  ]);
  get('ev-links').replaceChildren(table(['线路', '区界/方向', '容量', '基线占用', '策略占用', '策略承载者'], links));
}

async function load(payload) {
  current = payload;
  const {snapshot, result, policy_id: policyId} = payload;
  get('policy-id').textContent = policyId ? policyId.slice(0, 18) + '…' : '示例未入库';
  get('map-sub').textContent = `${snapshot.zones.length} 区 · ${snapshot.sites.length} 站 · ${snapshot.links.length} 线 · ${snapshot.rules.length} 规则 · ${snapshot.classes.length} 类别`;
  get('rule-sub').textContent = `${snapshot.rules.length} 条显式规则覆盖 ${snapshot.classes.length} 个业务类别`;
  drawMap(snapshot, result);
  renderRules(snapshot);
  renderTickets(result);
  renderEvidence(result);
  get('detail').classList.remove('open');
  const status = get('status');
  status.textContent = `预演完成：基线签发 ${result.summary.baseline_routed}/${result.summary.demands}，策略签发 ${result.summary.policy_routed}/${result.summary.demands}，规则卡点 ${result.summary.rule_denial_events} 处，挤占线路 ${result.summary.squeezed_links} 条。`;
  status.className = 'status ok';
}

async function boot() {
  try {
    await load(await request('policy/example'));
  } catch (failure) {
    get('status').textContent = failure.message;
  }

  const editor = get('editor');
  get('edit').onclick = () => {
    get('policy-text').value = JSON.stringify(current.snapshot, null, 2);
    get('policy-error').textContent = '';
    editor.showModal();
  };
  get('rerun').onclick = () => get('edit').click();
  get('policy-form').onsubmit = async event => {
    event.preventDefault();
    try {
      const snapshot = JSON.parse(get('policy-text').value);
      await load(await request('policy/rehearse', {snapshot}));
      editor.close();
    } catch (failure) {
      get('policy-error').textContent = failure.message;
    }
  };
  window.addEventListener('resize', () => current && drawMap(current.snapshot, current.result));
}

boot();
