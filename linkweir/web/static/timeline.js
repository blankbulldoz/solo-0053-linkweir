import {el, get} from './api.js';

export function drawTimeline(rows, index, mode, choose) {
  const first = rows[0].start;
  const last = rows.at(-1).end;
  const buttons = rows.map((row, i) => {
    const blocked = row[mode].tickets.filter(ticket => ticket.status === 'blocked').length;
    const leased = mode === 'rehearsal' && row[mode].leases?.length;
    const kind = blocked ? 'blocked' : leased ? 'leased' : mode === 'rehearsal' && row.changes.some(c => c.kind === 'rerouted') ? 'rerouted' : '';
    const button = el('button', undefined, kind);
    button.type = 'button';
    button.style.flexGrow = row.end - row.start;
    button.style.flexBasis = '0';
    button.setAttribute('aria-pressed', String(i === index));
    button.setAttribute('aria-label', `第 ${row.start} 至 ${row.end} 分钟，${blocked} 项阻断${leased ? `，生效租线 ${row[mode].leases.join('、')}` : ''}`);
    button.title = button.getAttribute('aria-label');
    button.onclick = () => { choose(i); get('segments').children[i]?.focus(); };
    return button;
  });
  get('segments').replaceChildren(...buttons);
  get('axis').replaceChildren(el('span', `${first} 分钟`), el('span', `${last} 分钟`));
  get('time-label').textContent = `${rows[index].start}–${rows[index].end} 分钟`;
}
