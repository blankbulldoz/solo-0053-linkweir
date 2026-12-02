import {el, get} from './api.js';

const tierLabel = {gold: '金级', silver: '银级', bulk: '批量'};

function naiveNote(naive) {
  return naive.status === 'blocked'
    ? `按提交顺序取首周期最早位置时，作业 ${naive.job} 再无合格排法。`
    : '按提交顺序取最早位置也能排下全部作业。';
}

export function drawCampaign(state) {
  const note = get('campaign-note');
  note.toggleAttribute('data-error', !state.planned);
  if (!state.planned) {
    const diagnosis = state.diagnosis;
    const first = diagnosis?.first;
    note.textContent = first
      ? `无可行排法；最先需要复查：${first.label}。`
      : '无可行排法；诊断未能定界，请缩小周期或空挡后再试。';
    get('campaign-cycles').replaceChildren(
      diagnosis?.constraints?.length
        ? table(['待复查约束', '周期', '业务等级', '说明'], diagnosis.constraints.map(row => [
          row.kind === 'quota' ? '额度' : '风险空挡',
          row.cycle ?? '跨周期', row.tier ? tierLabel[row.tier] : '—', row.label,
        ]))
        : el('p', '没有可列出约束。'));
    get('campaign-jobs').replaceChildren();
    get('campaign-gaps').replaceChildren();
    get('campaign-teams').replaceChildren();
    return;
  }
  const evidence = state.evidence;
  note.textContent = `全期 ${evidence.consumption.cycles.length} 个周期可行 · ${naiveNote(evidence.naive)}`;
  get('campaign-cycles').replaceChildren(table(
    ['周期', '班组', '区间', ...Object.values(tierLabel).map(t => `${t} 消耗 / 额度`)],
    evidence.consumption.cycles.map(cycle => [
      cycle.id, cycle.team, `${cycle.start}–${cycle.end} 分钟`,
      ...['gold', 'silver', 'bulk'].map(tier => `${cycle.used[tier]} / ${cycle.quotas[tier]}`),
    ])));
  get('campaign-jobs').replaceChildren(table(
    ['作业', '等级', '起点–终点', '本周期分钟', '跨周期分摊'],
    evidence.consumption.jobs.map(job => [
      job.name, tierLabel[job.tier], `${job.start}–${job.end}`, String(job.minutes),
      job.cycles.map(piece => `${piece.cycle}:${piece.minutes}`).join('、') || '—',
    ])));
  get('campaign-gaps').replaceChildren(table(
    ['风险组相邻作业', '风险组', '要求空挡', '实际间隔'],
    evidence.gaps.map(row => [row.jobs.join(' ↔ '), row.risks.join('、'),
      String(row.required), String(row.separation)])));
  get('campaign-teams').replaceChildren(table(
    ['班组', '周期', '剩余额度'],
    evidence.teams.map(team => [team.team, team.cycles.join('、'),
      ['gold', 'silver', 'bulk'].map(tier => `${tierLabel[tier]} ${team.remaining[tier]}`).join(' · ')])));
}

function table(headers, rows) {
  const node = el('table');
  const head = node.createTHead().insertRow();
  for (const header of headers) head.append(el('th', header));
  const body = node.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    tr.append(...row.map(value => el('td', value)));
  }
  return node;
}
