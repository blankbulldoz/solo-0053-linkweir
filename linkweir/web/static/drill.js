import {el, get, request} from './api.js';
import {table} from './readout.js';

const MODE_LABEL = {
  solo: '仅演练该组',
  extra: '组 + 半程额外线路',
  plan: '组 + 原定检修',
};

function renderCard(artifact) {
  const result = artifact.result;
  const summary = result.summary;
  const scenario = result.scenario;
  const card = el('section', undefined, 'drill-card');

  const head = el('div', undefined, 'drill-card-head');
  head.append(
    el('strong', `${MODE_LABEL[scenario.mode] ?? scenario.mode} · ${scenario.group.id}`),
    el('span', `${scenario.group.members.join('、')}｜${summary.segments} 段｜证据 ${artifact.id.slice(0, 12)}`),
  );
  const actions = el('div', undefined, 'drill-card-actions');
  const verifyButton = el('button', '独立复算');
  verifyButton.type = 'button';
  const verifyOut = el('span', '');
  verifyOut.className = 'drill-verify';
  verifyButton.onclick = async () => {
    verifyButton.disabled = true;
    verifyOut.className = 'drill-verify';
    try {
      const verdict = await request(`drill/runs/${artifact.id}/verify`);
      verifyOut.textContent = `复算一致 · ${verdict.result_hash.slice(0, 12)}`;
    } catch (failure) {
      verifyOut.textContent = `复算失败：${failure.message}`;
      verifyOut.classList.add('bad');
    } finally {
      verifyButton.disabled = false;
    }
  };
  const download = el('a', '下载组证据 JSON');
  download.href = `/api/drill/runs/${artifact.id}/download`;
  actions.append(verifyButton, verifyOut, download);
  head.append(actions);
  card.append(head);

  const metrics = el('div', undefined, 'drill-metrics');
  for (const [label, value] of [
    ['首次掉线', summary.first_drop_count],
    ['掉线后恢复承接', summary.takeover_count],
    ['无替代', summary.no_takeover_demand_ids.length],
    ['保持承载改道', summary.rerouted_count],
    ['阻断需求分钟', summary.blocked_demand_minutes],
  ]) {
    const metric = el('div', undefined, 'drill-metric');
    metric.append(el('strong', String(value)), el('span', label));
    metrics.append(metric);
  }
  card.append(metrics);

  if (result.impact.first_drops.length) {
    card.append(el('h4', '第一次掉线与替代承接'));
    const takeoverByDemand = new Map(result.impact.takeovers.map(item => [item.demand_id, item.takeover]));
    card.append(table(['业务', '需求 ID', '首掉分钟', '原因', '同约束对照路径', '承接路径'],
      result.impact.first_drops.map(drop => {
        const takeover = takeoverByDemand.get(drop.demand_id) ?? {};
        return [
          drop.requirement.name, drop.demand_id, String(drop.first_drop.at_minute),
          drop.first_drop.reason_label ?? drop.first_drop.reason,
          drop.first_drop.reference_path.join(' → ') || '—',
          takeover.path?.join(' → ') || '无替代（全程阻断）',
        ];
      })));
  } else {
    card.append(el('p', '本组退出在该约束下未造成相对同约束对照的新增掉线。', 'drill-ok'));
  }

  if (result.impact.reroutes.length) {
    card.append(el('h4', '替代线路承接（保持承载但改道）'));
    card.append(table(['业务', '需求 ID', '原路径', '承接路径', '新接入线路'],
      result.impact.reroutes.map(item => [
        item.requirement.name, item.demand_id,
        item.original_path.join(' → '), item.takeover_path.join(' → '),
        item.new_spans.join('、') || '—',
      ])));
  }

  const segments = el('details', undefined, 'drill-segments');
  segments.append(el('summary', `逐段结果（${result.segments.length} 段，可脱离整批单独复查）`));
  for (const segment of result.segments) {
    const block = el('div', undefined, 'drill-seg');
    block.append(el('h5', `[${segment.start}, ${segment.end}) 分钟`));
    block.append(table(['需求', '状态', '路径 / 阻断原因', '时延'],
      segment.tickets.map(ticket => [
        ticket.id,
        ticket.status === 'routed' ? '承载' : '阻断',
        ticket.path.length ? ticket.path.join(' → ')
          : `${ticket.reason_label ?? ticket.reason ?? ''}${ticket.limiters?.length ? `（限额 ${ticket.limiters.join('、')}）` : ''}`,
        ticket.delay == null ? '—' : `${ticket.delay} ms`,
      ])));
    if (segment.changes.length) {
      block.append(el('p', '本段变化：' + segment.changes.map(change => `${change.id}:${change.kind}`).join('、'),
        'drill-changes'));
    }
    segments.append(block);
  }
  card.append(segments);
  return card;
}

async function runBatch(view) {
  const error = get('drill-error');
  const status = get('drill-status');
  const results = get('drill-results');
  error.textContent = '';
  results.replaceChildren();

  const modes = [...document.querySelectorAll('input[name="drill-mode"]:checked')].map(input => input.value);
  const groups = [...get('drill-groups').selectedOptions].map(option => option.value);
  if (!modes.length) {
    error.textContent = '请至少选择一种约束';
    return;
  }
  if (!groups.length) {
    error.textContent = '请至少选择一个风险组（可点“全选”）';
    return;
  }
  const extra = modes.includes('extra') ? {span: get('drill-extra-span').value} : null;
  const at = get('drill-extra-at').value.trim();
  if (extra && at !== '') extra.start = Number(at);

  const button = get('drill-run');
  button.disabled = true;
  status.textContent = `正在演练 ${groups.length} 个组 × ${modes.length} 种约束…`;
  try {
    const batch = await request('drill/batch', {
      snapshot_id: view.snapshot_id, plan: view.plan, modes, groups, extra,
    });
    status.textContent = `批量完成：${batch.items.length} 份组结果（状态 ${batch.status}），逐份读回证据…`;
    for (const item of batch.items) {
      status.textContent = `正在复查 ${item.mode}/${item.group}…`;
      const artifact = await request(`drill/runs/${item.id}`);
      results.append(renderCard(artifact));
    }
    status.textContent = `全部 ${batch.items.length} 份组结果已展开；每份均可独立复算或下载。`;
  } catch (failure) {
    error.textContent = failure.message;
    status.textContent = '';
  } finally {
    button.disabled = false;
  }
}

export async function showDrill(view) {
  const dialog = get('drill-dialog');
  const error = get('drill-error');
  const status = get('drill-status');
  error.textContent = '';
  status.textContent = '';
  get('drill-results').replaceChildren();
  dialog.showModal();

  try {
    const inventory = await request('drill/groups', {snapshot_id: view.snapshot_id});
    const groupsSelect = get('drill-groups');
    groupsSelect.replaceChildren(...inventory.groups.map(group => {
      const option = el('option', `${group.id} · ${group.spans.join('、')}`);
      option.value = group.id;
      option.selected = true;
      return option;
    }));
    const spanSelect = get('drill-extra-span');
    spanSelect.replaceChildren(...view.snapshot.spans.map(span => {
      const option = el('option', `${span.id} · ${span.source}→${span.target} · ${span.capacity} Mbps`);
      option.value = span.id;
      return option;
    }));
    if ([...spanSelect.options].some(option => option.value === 'ei')) spanSelect.value = 'ei';
  } catch (failure) {
    error.textContent = `读取风险组清单失败：${failure.message}`;
  }

  get('drill-groups-all').onclick = () => {
    [...get('drill-groups').options].forEach(option => { option.selected = true; });
  };
  get('drill-groups-none').onclick = () => {
    [...get('drill-groups').options].forEach(option => { option.selected = false; });
  };
  get('drill-run').onclick = () => runBatch(view);
}
