import {el, get, request} from './api.js';
import {table} from './readout.js';

function item(label, actions) {
  const row = el('div', undefined, 'record-row');
  row.append(el('span', label), ...Object.entries(actions).map(([label, action]) => {
    const button = el('button', label);
    button.type = 'button';
    button.onclick = action;
    return button;
  }));
  return row;
}

export async function showLibrary(current, use) {
  const dialog = get('library');
  const error = get('library-error');
  const versions = get('versions');
  const revision = get('revision');
  error.textContent = ''; revision.replaceChildren(); versions.replaceChildren();
  dialog.showModal();
  const act = fn => async () => {
    error.textContent = '';
    try { await fn(); } catch (failure) { error.textContent = failure.message; }
  };
  get('file').value = '';
  get('file').onchange = act(async () => {
    const file = get('file').files[0];
    if (!file) return;
    if (file.size > 1_000_000) throw new Error('拓扑文件超过 1 MB');
    const imported = await request('topologies', JSON.parse(await file.text()));
    await use(imported);
    dialog.close();
  });
  await act(async () => {
    const {ids} = await request('topologies');
    for (const id of ids) {
      const entry = item(`${id.slice(0, 12)}${id === current ? ' · 当前' : ''}`, {
        '打开': act(async () => { await use(await request(`topologies/${id}`)); dialog.close(); }),
        '与当前比较': act(async () => {
          if (!current) throw new Error('请先打开一个拓扑');
          const diff = await request(`revisions/${current}/${id}`);
          const rows = Object.entries(diff).flatMap(([kind, types]) => [
            ...types.added.map(id => [kind, id, '新增']), ...types.removed.map(id => [kind, id, '移除']),
            ...types.changed.map(x => [kind, x.id, `${x.state === 'replaced' ? '替换' : '修改'} · ${x.fields.join('、')}`]),
          ]);
          revision.replaceChildren(rows.length ? table(['对象', 'ID', '变化'], rows) : el('p', '两版对象相同。'));
        }),
      });
      versions.append(entry);
    }
    if (!ids.length) versions.append(el('p', '暂无拓扑。'));
  })();
}

export async function showArchive(use) {
  const dialog = get('archive');
  const error = get('archive-error');
  const list = get('archive-list');
  const result = get('archive-result');
  error.textContent = ''; result.textContent = ''; list.replaceChildren();
  dialog.showModal();
  const act = fn => async () => {
    error.textContent = ''; result.textContent = '';
    try { await fn(); } catch (failure) { error.textContent = failure.message; }
  };
  await act(async () => {
    const {ids} = await request('archive');
    for (const id of ids) {
      const row = item(id.slice(0, 12), {
        '回看': act(async () => { use(await request(`archive/${id}`)); dialog.close(); }),
        '复算': act(async () => {
          const verification = await request(`archive/${id}/verify`);
          result.textContent = `复算一致 · ${verification.result_hash.slice(0, 20)}`;
        }),
      });
      const link = el('a', '下载 JSON');
      link.href = `/api/archive/${id}/download`;
      row.append(link);
      list.append(row);
    }
    if (!ids.length) list.append(el('p', '暂无档案。封存一次预演后会出现在这里。'));
  })();
}
