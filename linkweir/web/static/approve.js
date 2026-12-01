import {drawApproval, showApproval, showReviews, verdictHead, verdictTable} from './approval.js';
import {el, get, request} from './api.js';

let policy = {groups: []};
let reviews = [{id: 'window', window: {start: 0, end: 120}}];
let latest;
let view;
let rehearse;

async function loadExamples() {
  try {
    const [quota, luxia] = await Promise.all([request('quota-example'), request('luxia-example')]);
    policy = quota;
    reviews = luxia.reviews;
    get('parity').hidden = false;
    const run = (plan, label) => rehearse(plan, label).catch(failure => {
      get('status').textContent = failure.message;
      get('status').setAttribute('data-error', 'true');
    });
    get('parity-handover').onclick = () => run(luxia.plans.handover, '同分钟交接');
    get('parity-blink').onclick = () => run(luxia.plans.blink, '只恢复一分钟');
  } catch {
    get('parity').hidden = true;
  }
}

function status(text) {
  get('status').textContent = text;
  get('status').removeAttribute('data-error');
}

export function init(current, run) {
  view = current;
  rehearse = run;
  loadExamples();
  get('approve').onclick = () => {
    if (!view()) return;
    showApproval(view, policy, reviews, async payload => {
      latest = await request('assessments', payload);
      policy = payload.policy;
      reviews = payload.reviews;
      drawApproval(latest);
      get('review-open').disabled = false;
      get('review-group').disabled = false;
      status(`额度判定已封存 ${latest.id.slice(0, 12)} · 复用重放 ${latest.replay_id.slice(0, 12)}`);
    });
  };
  get('review-open').onclick = () => {
    if (!latest) return;
    showReviews(latest, async windows => {
      latest = await request(`assessments/${latest.id}/reviews`, {reviews: windows});
      return latest;
    });
  };
  get('review-group').onclick = async () => {
    if (!latest) return;
    try {
      const checked = await request(`assessments/${latest.id}/groups/${get('review-group-select').value}`);
      const row = checked.group;
      const box = el('div', undefined, 'approval-body');
      box.append(verdictHead(row), verdictTable({groups: [row]}),
        el('p', `只重算 ${row.name} · 与归档结论一致 · 复用重放 ${checked.replay_id.slice(0, 12)}`));
      get('approval').append(box);
    } catch (failure) {
      status(failure.message);
      get('status').setAttribute('data-error', 'true');
    }
  };
}
