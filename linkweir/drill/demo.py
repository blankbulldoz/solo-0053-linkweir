"""批量风险组演练的可复现演示与命令行入口。

- ``strait``：用 examples/strait.json（鹭峡，``ridge`` 与 ``shared-port``
  共含线路 ``ne``）跑全组 solo 批处理，以及 ridge/shared-port 在
  solo / extra（ei 半程退出）/ plan（原定检修仍在）三种约束下的矩阵，
  写出每组独立证据、证据台账与中文报告，并执行硬性语义断言。
- ``scale``：用 49 个大多不相交风险组的链网夹具，测量复用收益，
  演示中途取消一个组后的安全交付与补跑恢复，以及整批取消。
- ``run``：从请求 JSON 跑任意批量请求；``verify``：独立复算单组证据。
"""

import argparse
import csv
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from ..domain.plan import read_plan
from ..domain.snapshot import read_snapshot
from ..vault.folder import IntegrityError
from .analysis import analyze_group, make_artifact, verify_artifact
from .batch import run_drill_batch
from .cancel import CancelToken
from .fixture import (CANCEL_AT_SEGMENT, CANCEL_TARGET_GROUP, SCALE_WINDOW,
                      build_scale_snapshot)
from .request import drill_spec, read_drill_request, registered_groups

REPO_ROOT = Path(__file__).resolve().parents[2]
STRAIT_EXAMPLE = REPO_ROOT / 'examples' / 'strait.json'
DEFAULT_OUT = REPO_ROOT / 'drill-output'
STRAIT_WINDOW = {'start': 0, 'end': 120}
EXTRA_CHOICE = {'span': 'ei'}  # 东堤→外汊：鹭峡通往外汊的最终岸线段


# ---------------------------------------------------------------- 基础工具

def atomic_write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + '\n'
    handle, tmp = tempfile.mkstemp(dir=path.parent, prefix='.tmp-', suffix='.json')
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            stream.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def reset_dir(path):
    """清空并重建演示输出目录，保证取消场景不被上一轮残留产物干扰。"""
    path = Path(path)
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def artifact_sink(groups_dir, naming=None):
    groups_dir = Path(groups_dir)
    groups_dir.mkdir(parents=True, exist_ok=True)
    written = []

    def sink(artifact):
        if naming is None:
            name = f"{artifact['drill']['mode']}__{artifact['drill']['group']}.json"
        else:
            name = naming(artifact)
        path = groups_dir / name
        atomic_write_json(path, artifact)
        written.append(path)

    sink.written = written
    return sink


def load_artifacts(groups_dir):
    artifacts = {}
    for path in sorted(Path(groups_dir).glob('*.json')):
        artifact = json.loads(path.read_text(encoding='utf-8'))
        artifacts[(artifact['drill']['mode'], artifact['drill']['group'])] = (path, artifact)
    return artifacts


def verify_everything(artifacts, checks, prefix):
    all_ok = True
    for key, (path, artifact) in sorted(artifacts.items()):
        try:
            verdict = verify_artifact(artifact)
            checks.append({'name': f'{prefix}复算 {key[0]}/{key[1]}', 'ok': verdict['verified'],
                           'detail': f'{path.name} {verdict["id"][:16]}'})
        except IntegrityError as exc:
            all_ok = False
            checks.append({'name': f'{prefix}复算 {key[0]}/{key[1]}', 'ok': False,
                           'detail': str(exc)})
    return all_ok


def md_cell(value):
    text = '' if value is None else str(value)
    return text.replace('|', '/').replace('\n', ' ')


def clip(value, limit=180):
    text = md_cell(value)
    return text if len(text) <= limit else text[:limit] + '…（完整细节见 manifest）'


def md_table(headers, rows):
    lines = ['| ' + ' | '.join(headers) + ' |',
             '| ' + ' | '.join('---' for _ in headers) + ' |']
    for row in rows:
        lines.append('| ' + ' | '.join(md_cell(cell) for cell in row) + ' |')
    return '\n'.join(lines)


def build_ledger_rows(artifacts):
    rows = []
    for (mode, group), (path, artifact) in sorted(artifacts.items()):
        result = artifact['result']
        impact = result['impact']
        takeover_by_demand = {item['demand_id']: item['takeover']
                               for item in impact['takeovers']}
        for drop in impact['first_drops']:
            demand = drop['requirement']
            takeover = takeover_by_demand.get(drop['demand_id']) or {}
            rows.append({
                'record_type': 'first_drop', 'mode': mode, 'group': group,
                'artifact_id': artifact['id'], 'artifact_file': path.name,
                'demand_id': demand['id'], 'demand_name': demand['name'],
                'tier': demand['tier'], 'rate_mbps': demand['rate'], 'limit_ms': demand['limit'],
                'source': demand['source'], 'target': demand['target'],
                'demand_interval': f"[{demand['start']},{demand['end']})",
                'first_drop_at_minute': drop['first_drop']['at_minute'],
                'segment': f"[{drop['first_drop']['segment_start']},{drop['first_drop']['segment_end']})",
                'reason': drop['first_drop']['reason'],
                'reason_label': drop['first_drop']['reason_label'],
                'reference_path': ' → '.join(drop['first_drop']['reference_path']),
                'takeover_path': ' → '.join(takeover.get('path') or []),
                'alternative_spans': '、'.join(takeover.get('alternative_spans') or []),
                'link_limiters': '、'.join(drop['first_drop']['limiters'] or []),
            })
        for reroute in impact['reroutes']:
            demand = reroute['requirement']
            rows.append({
                'record_type': 'reroute', 'mode': mode, 'group': group,
                'artifact_id': artifact['id'], 'artifact_file': path.name,
                'demand_id': demand['id'], 'demand_name': demand['name'],
                'tier': demand['tier'], 'rate_mbps': demand['rate'], 'limit_ms': demand['limit'],
                'source': demand['source'], 'target': demand['target'],
                'demand_interval': f"[{demand['start']},{demand['end']})",
                'first_drop_at_minute': '', 'segment': '',
                'reason': 'rerouted', 'reason_label': '保持承载但改道',
                'reference_path': ' → '.join(reroute['original_path']),
                'takeover_path': ' → '.join(reroute['takeover_path']),
                'alternative_spans': '、'.join(reroute['alternative_spans']),
                'link_limiters': '',
            })
    return rows


LEDGER_COLUMNS = ['record_type', 'mode', 'group', 'artifact_id', 'artifact_file',
                  'demand_id', 'demand_name', 'tier', 'rate_mbps', 'limit_ms',
                  'source', 'target', 'demand_interval', 'first_drop_at_minute',
                  'segment', 'reason', 'reason_label', 'reference_path',
                  'takeover_path', 'alternative_spans', 'link_limiters']


def write_ledger(out_dir, rows, name='evidence-ledger'):
    atomic_write_json(Path(out_dir) / f'{name}.json',
                      {'kind': 'linkweir-drill-evidence-ledger/v1', 'rows': rows})
    csv_path = Path(out_dir) / f'{name}.csv'
    with csv_path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=LEDGER_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, '') for key in LEDGER_COLUMNS})
    return csv_path


# ---------------------------------------------------------------- 鹭峡核验

def load_strait():
    raw = json.loads(STRAIT_EXAMPLE.read_bytes().decode('utf-8'))
    snapshot = read_snapshot(raw['snapshot'])
    plan = read_plan(raw['plan'], snapshot)
    return raw, snapshot, plan


def check_strait(artifacts):
    checks = []

    def ck(name, condition, detail=''):
        checks.append({'name': name, 'ok': bool(condition), 'detail': str(detail)})
        return condition

    expected_keys = {('solo', g) for g in registered_groups(load_strait()[1])}
    expected_keys |= {('extra', g) for g in ('ridge', 'shared-port')}
    expected_keys |= {('plan', g) for g in ('ridge', 'shared-port')}
    ck('鹭峡矩阵共 11 份组级证据（7 组 solo + ridge/shared-port 的 extra/plan）',
       set(artifacts) == expected_keys, f'实际 {sorted(f"{m}/{g}" for m, g in artifacts)}')
    verify_everything(artifacts, checks, '鹭峡 ')

    def result(key):
        return artifacts[key][1]['result']

    def drops(key):
        return {item['demand_id']: item for item in result(key)['impact']['first_drops']}

    def takeover_map(key):
        return {item['demand_id']: item['takeover'] for item in result(key)['impact']['takeovers']}

    def reroute_map(key):
        return {item['demand_id']: item for item in result(key)['impact']['reroutes']}

    ridge_solo = result(('solo', 'ridge'))
    ck('ridge 单组退出：唯一首次掉线是 silver-relay（北坪→外汊）',
       ridge_solo['summary']['dropped_demand_ids'] == ['silver-relay'],
       ridge_solo['summary']['dropped_demand_ids'])
    fd = drops(('solo', 'ridge'))['silver-relay']['first_drop']
    ck('ridge/solo：silver-relay 在其生效首段 [15,34)（第 15 分钟）无可达线路',
       fd['at_minute'] == 15 and fd['reason'] == 'unreachable',
       f"at={fd['at_minute']} reason={fd['reason']}")
    ck('ridge/solo：silver-relay 全窗无替代承接（北坪出向 ns/ne 同属 ridge）',
       ridge_solo['summary']['no_takeover_demand_ids'] == ['silver-relay'])
    rer = reroute_map(('solo', 'ridge'))
    ck('ridge/solo：gold-pulse、bulk-mirror、shore-sync 由南线替代承接并改道',
       {'gold-pulse', 'bulk-mirror', 'shore-sync'} <= set(rer),
       sorted(rer))
    ck('ridge/solo：替代边台账覆盖 fm/mi/ie/ei/me',
       {'fm', 'mi', 'ie', 'ei', 'me'} <= set(ridge_solo['summary']['alternative_span_ids']),
       ridge_solo['summary']['alternative_span_ids'])

    sp_solo = result(('solo', 'shared-port'))
    ck('shared-port 单组退出：唯一首次掉线是 east-return（东堤→北坪，依赖 en）',
       sp_solo['summary']['dropped_demand_ids'] == ['east-return'],
       sp_solo['summary']['dropped_demand_ids'])
    fd = drops(('solo', 'shared-port'))['east-return']['first_drop']
    ck('shared-port/solo：east-return 第 34 分钟首段即无可达线路',
       fd['at_minute'] == 34 and fd['reason'] == 'unreachable',
       f"at={fd['at_minute']} reason={fd['reason']}")
    ck('shared-port/solo：east-return 无替代承接，且其余需求路径不变',
       sp_solo['summary']['no_takeover_demand_ids'] == ['east-return']
       and sp_solo['summary']['rerouted_demand_ids'] == [],
       (sp_solo['summary']['no_takeover_demand_ids'], sp_solo['summary']['rerouted_demand_ids']))

    ridge_extra = result(('extra', 'ridge'))
    ext_drops = ridge_extra['summary']['dropped_demand_ids']
    ck('ridge+半程 ei 退出：掉线顺序为 silver-relay@15、gold-pulse@60',
       ext_drops == ['silver-relay', 'gold-pulse'], ext_drops)
    gd = drops(('extra', 'ridge'))['gold-pulse']['first_drop']
    ck('ridge+extra：gold-pulse 在半程时刻 60 新增掉线且无承接（ei 与 sl/li 两条外汊入口同时失效）',
       gd['at_minute'] == 60 and gd['reason'] == 'unreachable'
       and 'gold-pulse' in ridge_extra['summary']['no_takeover_demand_ids'],
       f"at={gd['at_minute']} reason={gd['reason']}")
    ck('ridge+extra：额外线 ei 为 [60,120) cap0，且不属于 ridge 成员（约束不重复）',
       ridge_extra['scenario']['extra'] == {'span': 'ei', 'start': 60, 'end': 120, 'cap': 0}
       and ridge_extra['scenario']['extra_overlaps_group'] is False,
       ridge_extra['scenario']['extra'])

    sp_extra = result(('extra', 'shared-port'))
    ck('shared-port+半程 ei 退出：组归因掉线仍只有 east-return@34',
       sp_extra['summary']['dropped_demand_ids'] == ['east-return'],
       sp_extra['summary']['dropped_demand_ids'])

    ridge_plan = result(('plan', 'ridge'))
    ck('ridge+原定检修：组归因首次掉线仍只有 silver-relay@15',
       ridge_plan['summary']['dropped_demand_ids'] == ['silver-relay']
       and drops(('plan', 'ridge'))['silver-relay']['first_drop']['at_minute'] == 15,
       ridge_plan['summary']['dropped_demand_ids'])

    sp_plan = result(('plan', 'shared-port'))
    plan_drops = sp_plan['summary']['dropped_demand_ids']
    ck('shared-port+原定检修：east-return@34 先掉，silver-relay@65 因容量连锁再掉',
       plan_drops == ['east-return', 'silver-relay'], plan_drops)
    sd = drops(('plan', 'shared-port'))['silver-relay']['first_drop']
    ck('shared-port/plan：silver-relay 65–78 段容量阻断，限额边为 sl、li',
       sd['at_minute'] == 65 and sd['reason'] == 'capacity' and sd['limiters'] == ['sl', 'li'],
       f"at={sd['at_minute']} reason={sd['reason']} lim={sd['limiters']}")
    st = takeover_map(('plan', 'shared-port'))['silver-relay']
    ck('shared-port/plan：silver-relay 在 78 分钟检修边界后由 ns→sl→li 承接恢复',
       st.get('path') == ['ns', 'sl', 'li'] and st.get('segment_start') == 78,
       st.get('path'))
    return checks


def _drop_rows_for_report(artifact):
    impact = artifact['result']['impact']
    takeover_by_demand = {item['demand_id']: item['takeover'] for item in impact['takeovers']}
    rows = []
    for drop in impact['first_drops']:
        demand = drop['requirement']
        takeover = takeover_by_demand.get(drop['demand_id']) or {}
        rows.append([
            demand['id'], demand['name'], demand['tier'], f"{demand['rate']} Mbps",
            f"{demand['source']}→{demand['target']}", f"{demand['limit']} ms",
            f"[{demand['start']},{demand['end']})",
            drop['first_drop']['at_minute'], drop['first_drop']['reason_label'],
            ' → '.join(drop['first_drop']['reference_path']) or '—',
            ' → '.join(takeover.get('path') or []) or '无替代（全程阻断）',
            '、'.join(takeover.get('alternative_spans') or []) or '—',
        ])
    if not rows:
        rows.append(['—', '—', '—', '—', '—', '—', '—', '—', '无组归因掉线', '—', '—', '—'])
    return rows


def render_strait_report(artifacts, checks, batch_all, batch_matrix):
    lines = []
    lines.append('# 鹭峡场景 · 物理风险组退出批量演练报告')
    lines.append('')
    lines.append('场景：`examples/strait.json`（鹭峡骨干环，8 站 / 14 有向线路 / 5 需求 / 3 项原定检修）。'
                 f"观察窗 [{STRAIT_WINDOW['start']},{STRAIT_WINDOW['end']}) 分钟。"
                 '关键结构：线路 `ne`（北坪→东堤）同时登记在 `ridge` 与 `shared-port` 两个风险组；'
                 '`ridge` 另含 `ns`、`sl`，`shared-port` 另含 `en`。')
    lines.append('')
    lines.append('## 1. 三种约束的定义')
    lines.append('')
    lines.append('| 约束模式 | 组退出 | 额外半程线路 | 原定检修（11号纤芯切换三作业） |')
    lines.append('| --- | --- | --- | --- |')
    lines.append('| `solo` 仅演练一个组 | 该组全部成员整窗 cap=0 | 无 | 作业不生效（仅沿用窗口与固定绑定策略） |')
    lines.append('| `extra` 同时退掉该时段额外线路 | 同上 | 指定 `ei`（东堤→外汊）在第 60 分钟（窗口中点）起 cap=0 至 120 | 作业不生效 |')
    lines.append('| `plan` 原定检修仍在 | 同上 | 无 | `wo-west` fn-a[25,65) cap40、`wo-spire` se[42,78) cap0、`wo-coast` ei[58,85) cap102 全部生效 |')
    lines.append('')
    lines.append('对照侧使用同一时轴与同一环境约束、但不含被演练组；因此“首次掉线”是该组退出的增量归因，'
                 '每条记录都带需求完整字段（可导回拓扑需求）与证据哈希。')
    lines.append('')
    lines.append('## 2. 每组总览（11 份独立证据）')
    lines.append('')
    overview = []
    for key in sorted(artifacts):
        mode, group = key
        path, artifact = artifacts[key]
        summary = artifact['result']['summary']
        overview.append([
            mode, group, '、'.join(artifact['result']['scenario']['group']['members']),
            summary['first_drop_count'], '、'.join(summary['dropped_demand_ids']) or '—',
            summary['takeover_count'], '、'.join(summary['no_takeover_demand_ids']) or '—',
            summary['rerouted_count'], '、'.join(summary['alternative_span_ids']) or '—',
            artifact['id'][:16],
        ])
    lines.append(md_table(['模式', '风险组', '成员线路', '首次掉线数', '掉线需求', '恢复承接数',
                           '无承接需求', '改道需求数', '替代线路', '证据 ID 前 16'], overview))
    lines.append('')
    lines.append('## 3. ridge / shared-port 共含 `ne` 的三约束明细')
    matrix_keys = [('solo', 'ridge'), ('extra', 'ridge'), ('plan', 'ridge'),
                   ('solo', 'shared-port'), ('extra', 'shared-port'), ('plan', 'shared-port')]
    for section, (mode, group) in enumerate(matrix_keys, start=1):
        path, artifact = artifacts[(mode, group)]
        lines.append(f"### 3.{section} `{mode}` × `{group}`"
                     f"（证据 `{artifact['id'][:16]}`，文件 `groups/{path.name}`）")
        lines.append('')
        lines.append(md_table(['需求 ID', '名称', '等级', '速率', '源→宿', '时延上限', '需求区间',
                               '首次掉线(分)', '原因', '对照路径', '承接路径', '替代线路'],
                              _drop_rows_for_report(artifact)))
        lines.append('')
        reroute_rows = []
        for reroute in artifact['result']['impact']['reroutes']:
            reroute_rows.append([
                reroute['demand_id'], reroute['requirement']['name'],
                ' → '.join(reroute['original_path']), ' → '.join(reroute['takeover_path']),
                '、'.join(reroute['new_spans']) or '—',
                f"{len(reroute['transitions'])} 个切片",
            ])
        if reroute_rows:
            lines.append('保持承载但改道的业务（替代线路承接）：')
            lines.append('')
            lines.append(md_table(['需求', '名称', '原路径', '承接路径', '新接入线路', '逐段变化'], reroute_rows))
            lines.append('')
        lines.append(f"逐段结果见证据文件 `groups/{path.name}` 的 `result.segments`"
                     '（每段含双侧票据、最终线路占用与 changes）；'
                     f"独立复算：`python3 -m linkweir.drill verify drill-output/strait/groups/{path.name}`。")
        lines.append('')
    lines.append('## 4. 其余五个已登记风险组（solo）结论')
    lines.append('')
    for group in registered_groups(load_strait()[1]):
        if group in ('ridge', 'shared-port'):
            continue
        path, artifact = artifacts[('solo', group)]
        summary = artifact['result']['summary']
        lines.append(f"- **{group}**（成员 {'、'.join(artifact['result']['scenario']['group']['members'])}）："
                     f"首次掉线 {summary['first_drop_count']} 项"
                     f"（{'、'.join(summary['dropped_demand_ids']) or '无'}）；"
                     f"无承接：{'、'.join(summary['no_takeover_demand_ids']) or '无'}；"
                     f"改道：{'、'.join(summary['rerouted_demand_ids']) or '无'}；"
                     f"替代线路：{'、'.join(summary['alternative_span_ids']) or '—'}。"
                     f"证据 `{path.name}`。")
    lines.append('')
    lines.append('## 5. 断言与复查')
    lines.append('')
    lines.append(md_table(['检查', '结果', '细节'],
                          [[c['name'], '通过' if c['ok'] else '失败', clip(c['detail'])]
                           for c in checks]))
    lines.append('')
    lines.append('## 6. 复现入口')
    lines.append('')
    lines.append('```sh')
    lines.append('python3 -m linkweir.drill strait          # 重新生成本目录全部证据与报告')
    lines.append('python3 -m linkweir --check=drill         # 经真实 HTTP 服务校验批量 API')
    lines.append('python3 -m linkweir.drill verify drill-output/strait/groups/solo__ridge.json')
    lines.append('```')
    lines.append('')
    lines.append('HTTP：`POST /api/drill/batch`（请求体同本演示矩阵）、'
                 '`POST /api/drill/group`、`GET /api/drill/runs/<id>`、'
                 '`GET /api/drill/runs/<id>/verify`、`GET /api/drill/runs/<id>/download`。')
    lines.append('')
    return '\n'.join(lines)


def run_strait(out_dir=DEFAULT_OUT / 'strait'):
    out = Path(out_dir)
    reset_dir(out)
    groups_dir = out / 'groups'
    raw, snapshot, _plan = load_strait()
    sink = artifact_sink(groups_dir)
    base = {'window': STRAIT_WINDOW, 'plan': raw['plan']}
    batch_all = run_drill_batch(
        snapshot, {**base, 'modes': ['solo'], 'groups': 'all'}, sink=sink)
    batch_matrix = run_drill_batch(
        snapshot,
        {**base, 'modes': ['solo', 'extra', 'plan'],
         'groups': ['ridge', 'shared-port'], 'extra': dict(EXTRA_CHOICE)},
        sink=sink)
    artifacts = load_artifacts(groups_dir)
    checks = check_strait(artifacts)
    ledger = build_ledger_rows(artifacts)
    write_ledger(out, ledger)
    manifest = {
        'kind': 'linkweir-drill-output-manifest/v1',
        'scenario': 'examples/strait.json',
        'window': STRAIT_WINDOW,
        'extra_choice': EXTRA_CHOICE,
        'group_files': {f"{m}__{g}": str((groups_dir / f'{m}__{g}.json').relative_to(out))
                        for m, g in sorted(artifacts)},
        'batches': {'all_solo': batch_all['reuse'], 'matrix': batch_matrix['reuse']},
        'checks': checks,
        'ledger_rows': len(ledger),
    }
    atomic_write_json(out / 'strait-manifest.json', manifest)
    write_text(out / 'STRAIT_DRILL_REPORT.md',
               render_strait_report(artifacts, checks, batch_all, batch_matrix))
    failed = [c for c in checks if not c['ok']]
    print(f'[strait] {len(artifacts)} 份组证据，{len(checks)} 项检查，'
          f'{len(failed)} 项失败；输出 {out}')
    for check in checks:
        if not check['ok']:
            print(f"  FAIL {check['name']}: {check['detail']}")
    return {'out': out, 'checks': checks, 'failed': len(failed), 'artifacts': artifacts}


# ---------------------------------------------------------------- 规模与取消演示

def naive_all_groups(snapshot, request):
    """不共享任何对照/拓扑的朴素逐组成本：每组各自重放双侧并封存。"""
    elapsed = 0.0
    slice_runs = 0
    for group in request['groups']:
        spec = drill_spec(request, 'solo', group)
        begun = time.perf_counter()
        result = analyze_group(snapshot, spec)
        make_artifact(snapshot, spec, result)
        elapsed += (time.perf_counter() - begun) * 1000
        slice_runs += 2 * result['summary']['segments']
    return round(elapsed, 2), slice_runs


def run_scale(out_dir=DEFAULT_OUT / 'scale', segment_count=45):
    out = Path(out_dir)
    reset_dir(out)
    groups_dir = out / 'groups'
    snapshot = read_snapshot(build_scale_snapshot(segment_count))
    payload = {'window': SCALE_WINDOW, 'modes': ['solo'], 'groups': 'all'}
    request = read_drill_request(payload, snapshot)

    from ..engine.topology import Topology
    topo = Topology(snapshot)
    seg_groups = sorted(g for g in request['groups'] if g.startswith('seg-'))
    disjoint = all(not (set(topo.risks[a]) & set(topo.risks[b]))
                   for i, a in enumerate(seg_groups) for b in seg_groups[i + 1:])

    naive_ms, naive_slice_runs = naive_all_groups(snapshot, request)

    memory_artifacts = {}
    begun = time.perf_counter()
    reused = run_drill_batch(
        snapshot, payload,
        sink=lambda artifact: memory_artifacts.__setitem__(artifact['drill']['group'], artifact))
    reused_ms = round((time.perf_counter() - begun) * 1000, 2)

    checks = []

    def ck(name, condition, detail=''):
        checks.append({'name': name, 'ok': bool(condition), 'detail': str(detail)})

    ck(f'夹具含至少 40 个风险组（实际 {len(request["groups"])}）',
       len(request['groups']) >= 40, sorted(request['groups']))
    ck('45 个 seg-* 主体风险组的成员线路两两不相交', disjoint,
       f'seg 组 {len(seg_groups)} 个；另有 alt-ring 与 3 个 cross 重叠组')
    ck('复用批处理只构造 1 次拓扑、每模式只做 1 次对照重放',
       reused['reuse']['topology_builds'] == 1
       and reused['reuse']['reference_replays'] == 1,
       reused['reuse'])
    ck('切片重放计数：朴素 1372 次 vs 复用 700 次（49 组 × 14 片）',
       naive_slice_runs == 2 * len(request['groups']) * 14
       and reused['reuse']['total_slice_runs'] == (1 + len(request['groups'])) * 14,
       {'naive_slice_runs': naive_slice_runs,
        'reused_slice_runs': reused['reuse']['total_slice_runs']})

    # —— 中途取消一个组（在 seg-20 的第 3 个切片边界）——
    token = CancelToken()
    cancel_events = []

    def progress(event):
        if event['type'] == 'segment' and event['group'] == CANCEL_TARGET_GROUP \
                and event['index'] == CANCEL_AT_SEGMENT:
            token.cancel_group(CANCEL_TARGET_GROUP)
        if event['type'] in ('group-cancelled', 'batch-cancelled'):
            cancel_events.append(event)

    sink = artifact_sink(groups_dir, naming=lambda art: f"{art['drill']['group']}.json")
    cancel_batch = run_drill_batch(snapshot, payload, token=token, sink=sink, progress=progress)
    files_after_cancel = sorted(p.name for p in groups_dir.glob('*.json'))
    ck('单组取消后批处理状态为 completed_with_cancelled_groups',
       cancel_batch['status'] == 'completed_with_cancelled_groups', cancel_batch['status'])
    ck('恰好 48 个组完整交付，seg-20 标记 cancelled 且无文件',
       len(cancel_batch['items']) == 48
       and any(c['group'] == CANCEL_TARGET_GROUP and c['status'] == 'cancelled'
               for c in cancel_batch['cancelled'])
       and len(files_after_cancel) == 48
       and not (groups_dir / f'{CANCEL_TARGET_GROUP}.json').exists(),
       {'items': len(cancel_batch['items']), 'files': len(files_after_cancel),
        'cancelled': cancel_batch['cancelled']})
    cancel_artifacts = load_artifacts(groups_dir)
    verify_everything(cancel_artifacts, checks, '取消批次已交付 ')

    # —— 补跑被取消的组（仍走批量入口，单组请求）——
    resume_sink = artifact_sink(groups_dir, naming=lambda art: f"{art['drill']['group']}.json")
    resume = run_drill_batch(
        snapshot,
        {'window': SCALE_WINDOW, 'modes': ['solo'], 'groups': [CANCEL_TARGET_GROUP]},
        sink=resume_sink)
    target_path = groups_dir / f'{CANCEL_TARGET_GROUP}.json'
    target_verdict = verify_artifact(json.loads(target_path.read_text(encoding='utf-8')))
    all_files = sorted(groups_dir.glob('*.json'))
    ck('取消组补跑成功并独立复算一致，最终 49 份组证据齐全',
       resume['status'] == 'completed' and len(resume['items']) == 1
       and target_verdict['verified'] and len(all_files) == len(request['groups']),
       {'resume': resume['status'], 'target_id': target_verdict['id'][:16],
        'files': len(all_files)})
    final_artifacts = load_artifacts(groups_dir)
    verify_everything(final_artifacts, checks, '补跑后全量 ')

    # —— 整批取消：第 5 个组 seg-00 开始时请求全局停止 ——
    global_dir = out / 'global-cancel' / 'groups'
    global_dir.mkdir(parents=True, exist_ok=True)
    token2 = CancelToken()

    def progress2(event):
        if event['type'] == 'group-start' and event['group'] == 'seg-00':
            token2.cancel()

    sink2 = artifact_sink(global_dir, naming=lambda art: f"{art['drill']['group']}.json")
    global_batch = run_drill_batch(snapshot, payload, token=token2, sink=sink2, progress=progress2)
    global_files = sorted(p.name for p in global_dir.glob('*.json'))
    ck('整批取消：前 4 个无交集组（alt-ring + 3 cross）已安全交付，状态 cancelled',
       global_batch['status'] == 'cancelled' and len(global_batch['items']) == 4
       and len(global_files) == 4 and len(global_batch['pending']) == 45
       and not (global_dir / 'seg-00.json').exists(),
       {'status': global_batch['status'], 'items': len(global_batch['items']),
        'files': global_files, 'pending': len(global_batch['pending'])})
    global_artifacts = load_artifacts(global_dir)
    verify_everything(global_artifacts, checks, '整批取消已交付 ')

    ledger = build_ledger_rows(final_artifacts)
    write_ledger(out, ledger, name='scale-evidence-ledger')

    timing = {
        'naive_each_group_full_analyze_and_artifact_ms': naive_ms,
        'reused_batch_wall_ms_in_memory': reused_ms,
        'cancellation_batch_wall_ms': cancel_batch['reuse']['wall_ms'],
        'naive_slice_runs': naive_slice_runs,
        'reused_slice_runs': reused['reuse']['total_slice_runs'],
        'reuse_detail': reused['reuse'],
        'machine_note': '耗时随机器负载变化；切片重放次数是确定性的复用收益证据。',
    }
    manifest = {
        'kind': 'linkweir-scale-demo-manifest/v1',
        'fixture': build_scale_snapshot(segment_count)['name'],
        'group_count': len(request['groups']),
        'timing': timing,
        'cancellation': {
            'target': CANCEL_TARGET_GROUP, 'cancel_at_segment': CANCEL_AT_SEGMENT,
            'cancel_batch_status': cancel_batch['status'],
            'delivered': len(cancel_batch['items']),
            'cancelled': cancel_batch['cancelled'],
            'resume_status': resume['status'],
            'final_files': len(all_files),
        },
        'global_cancel': {
            'status': global_batch['status'], 'delivered': len(global_batch['items']),
            'pending': len(global_batch['pending']), 'files': global_files,
        },
        'checks': checks,
    }
    atomic_write_json(out / 'scale-manifest.json', manifest)
    write_text(out / 'SCALE_REUSE_REPORT.md',
               render_scale_report(snapshot, request, timing, cancel_batch, resume,
                                   global_batch, checks, len(ledger)))
    failed = [c for c in checks if not c['ok']]
    print(f'[scale] {len(request["groups"])} 组夹具；取消交付 48 + 补跑 1；'
          f'{len(checks)} 项检查，{len(failed)} 项失败；输出 {out}')
    for check in checks:
        if not check['ok']:
            print(f"  FAIL {check['name']}: {check['detail']}")
    return {'out': out, 'checks': checks, 'failed': len(failed), 'manifest': manifest}


def render_scale_report(snapshot, request, timing, cancel_batch, resume, global_batch, checks,
                        ledger_rows):
    topo_groups = registered_groups(snapshot)
    lines = []
    lines.append('# 40+ 不相交风险组 · 复用收益与中途取消安全交付演练')
    lines.append('')
    lines.append('## 1. 夹具')
    lines.append('')
    lines.append(f"- 拓扑：`{snapshot['name']}`，{len(snapshot['sites'])} 站点、"
                 f"{len(snapshot['spans'])} 条有向线路、{len(snapshot['demands'])} 项需求。")
    lines.append(f"- 登记风险组 **{len(topo_groups)}** 个：`seg-00..seg-44` 共 45 个互斥单线段组"
                 '（主体两两不相交）；`alt-ring` 聚合 45 条平行绕行线；'
                 '`cross-alpha/beta/gamma` 各含一条跨接捷径并与一个 seg 组共享主干（少量重叠）。')
    lines.append("- 需求：6 条 s00→s45 金级长途流 + 45 条逐段本地流；本地流窗口按 9 个时刻错开，"
                 '每个组演练产生 14 个时间切片，使取消发生在组内切片边界。')
    lines.append('')
    lines.append('## 2. 哪些工作被复用，减少了等待')
    lines.append('')
    lines.append('| 工作项 | 朴素逐组做法 | 批量复用做法 |')
    lines.append('| --- | --- | --- |')
    lines.append('| 拓扑图 / 风险组映射 | 每组重建一次（49 次） | 整批构造 1 次 |')
    lines.append('| 规范化快照与内容摘要 | 每组重复 | 请求解析时一次 |')
    lines.append('| 事件时轴 | 每组重算 | 每种约束模式 1 条轴（solo 仅 1 条） |')
    lines.append('| 无组对照重放 | 每组都重放双侧（49 次对照） | 每模式 1 次对照，同模式所有组共享 |')
    lines.append('| 组退出逐段重放 | 49 组 × 14 片 | 同样 49 × 14（不可复用的核心计算） |')
    lines.append('| 证据发布 | 每组自行落盘 | 每组算完立即原子发布，内容寻址去重 |')
    lines.append('')
    lines.append(md_table(['指标', '朴素（每组双侧全算+封存）', '复用批量'],
                          [['墙钟耗时 (ms，本机实测)', timing['naive_each_group_full_analyze_and_artifact_ms'],
                            timing['reused_batch_wall_ms_in_memory']],
                           ['切片重放次数（确定性）', timing['naive_slice_runs'],
                            timing['reused_slice_runs']],
                           ['拓扑构造次数', 49, timing['reuse_detail']['topology_builds']],
                           ['对照重放次数', 49, timing['reuse_detail']['reference_replays']]]))
    lines.append('')
    lines.append(f"确定性收益：切片重放从 {timing['naive_slice_runs']} 次降到 "
                 f"{timing['reused_slice_runs']} 次（减少约 "
                 f"{round(100 * (1 - timing['reused_slice_runs'] / timing['naive_slice_runs']))}%）；"
                 '墙钟随机器负载波动，以 `scale-manifest.json` 中实测为准。'
                 '此外各组结果相互独立、规格内容寻址，可把组级任务分发到多进程/多机，'
                 '或按证据 ID 跳过已完成组——本次的“补跑一组”就是这种续跑。')
    lines.append('')
    lines.append('## 3. 中途取消一个组：仍可安全交付什么')
    lines.append('')
    lines.append(f"演练在 `{CANCEL_TARGET_GROUP}` 的第 {CANCEL_AT_SEGMENT + 1} 个切片边界"
                 f"（共 14 片）发出单组取消。批量调度把该组标记为 `cancelled` 并继续其余组：")
    lines.append('')
    lines.append(md_table(['环节', '结果'], [
        ['取消批次状态', cancel_batch['status']],
        ['已完整交付并落盘的组', f"{len(cancel_batch['items'])} / {len(request['groups'])}"],
        ['被取消组', f"{CANCEL_TARGET_GROUP}（无 JSON 文件、无证据 ID、无哈希）"],
        ['已交付证据独立复算', '全部 `verify_artifact` 通过（见检查清单）'],
        ['补跑被取消组', f"{resume['status']}，{len(resume['items'])} 份，复算一致"],
        ['补跑后组证据总数', '49 / 49，全部可脱离整批逐段复查'],
        ['证据台账行数', ledger_rows],
    ]))
    lines.append('')
    lines.append('安全边界：组证据只在整组全部切片计算、归因、哈希完成后才通过原子替换发布；'
                 '在途取消的组不留下半成品文件；已发布文件内嵌完整快照与规格，'
                 '用 `python3 -m linkweir.drill verify <file>` 即可独立重算。')
    lines.append('')
    lines.append('## 4. 整批取消的对照演练')
    lines.append('')
    lines.append(f"在第 5 个组 `seg-00` 开始时请求全局停止：状态 `{global_batch['status']}`，"
                 f"前 4 个组（alt-ring、cross-alpha、cross-beta、cross-gamma）已交付且复算通过，"
                 f"其余 {len(global_batch['pending'])} 个键列入 `pending`，不产生任何证据文件。")
    lines.append('')
    lines.append('## 5. 检查清单')
    lines.append('')
    lines.append(md_table(['检查', '结果', '细节'],
                          [[c['name'], '通过' if c['ok'] else '失败', clip(c['detail'])]
                           for c in checks]))
    lines.append('')
    lines.append('## 6. 复现')
    lines.append('')
    lines.append('```sh')
    lines.append('python3 -m linkweir.drill scale          # 重跑夹具、计时、取消与补跑')
    lines.append('python3 -m linkweir.drill verify drill-output/scale/groups/seg-20.json')
    lines.append('```')
    lines.append('')
    return '\n'.join(lines)


# ---------------------------------------------------------------- 任意请求 / 复算 / CLI

def run_request(request_path, out_dir):
    doc = json.loads(Path(request_path).read_text(encoding='utf-8'))
    if isinstance(doc.get('snapshot'), dict):
        snapshot = read_snapshot(doc.pop('snapshot'))
    elif doc.get('snapshot_file'):
        source = json.loads(Path(doc['snapshot_file']).read_text(encoding='utf-8'))
        snapshot = read_snapshot(source.get('snapshot', source))
    elif doc.get('example'):
        raw, snapshot, _ = load_strait()
        doc.setdefault('plan', raw['plan'])
    else:
        raise SystemExit('请求文件需要内嵌 snapshot、snapshot_file 或 example: "strait"')
    out = Path(out_dir)
    sink = artifact_sink(out / 'groups')
    report = run_drill_batch(snapshot, doc, sink=sink)
    artifacts = load_artifacts(out / 'groups')
    verify_everything(artifacts, [], '请求 ')
    atomic_write_json(out / 'batch-manifest.json', report)
    ledger = build_ledger_rows(artifacts)
    write_ledger(out, ledger)
    print(f"[run] status={report['status']} items={len(report['items'])} "
          f"files={len(artifacts)} out={out}")
    return 0 if report['status'] in ('completed', 'completed_with_cancelled_groups') else 1


def run_verify(artifact_path):
    artifact = json.loads(Path(artifact_path).read_text(encoding='utf-8'))
    try:
        verdict = verify_artifact(artifact)
    except IntegrityError as exc:
        print(f'VERIFY FAIL {artifact_path}: {exc}', file=sys.stderr)
        return 1
    print(f"VERIFY OK {artifact_path} {verdict['mode']}/{verdict['group']} "
          f"id={verdict['id'][:24]}")
    return 0


def write_index(out_root, strait_result, scale_result):
    out_root = Path(out_root)
    lines = [
        '# Linkweir 物理风险组批量演练 · 交付索引',
        '',
        '本目录由 `python3 -m linkweir.drill all` 生成，包含两套可独立复查的演练：',
        '',
        '## 鹭峡场景（ridge 与 shared-port 共含 ne）',
        '',
        f"- 报告：[`strait/STRAIT_DRILL_REPORT.md`](strait/STRAIT_DRILL_REPORT.md)",
        f"- 清单：`strait/strait-manifest.json`；证据台账：`strait/evidence-ledger.csv` / `.json`",
        f"- 每组逐段证据：`strait/groups/<mode>__<group>.json`（{len(strait_result['artifacts'])} 份，均可 `verify`）",
        f"- 硬性检查：{sum(1 for c in strait_result['checks'] if c['ok'])}/{len(strait_result['checks'])} 通过",
        '',
        '核心结论（三种约束）：',
        '- `solo/ridge`：`silver-relay` 第 15 分钟首先掉线且无替代（北坪所有出向线 ns/ne 同属 ridge）；'
        'gold-pulse、bulk-mirror、shore-sync 改走 fm/mi/ie/ei 与 fm/me 等南线。',
        '- `solo/shared-port`：`east-return` 第 34 分钟首先掉线且无替代（东堤→北坪仅剩 en，同组退出）。',
        '- `extra`（ei 第 60 分钟半程退出）：ridge 情景下 `gold-pulse` 在第 60 分钟新增掉线'
        '（ei 与经 sl/li 的外汊入口同时失效）；shared-port 情景组归因掉线仍只有 east-return。',
        '- `plan`（原定三作业仍在）：shared-port 叠加 wo-spire 关 se、wo-coast 限 ei 后，'
        'silver-relay 在 65–78 段因 gold 改占 ns/sl/li 而容量阻断（限额 sl、li），78 分钟后由 ns→sl→li 承接恢复。',
        '',
        '## 40+ 风险组复用与取消演示',
        '',
        f"- 报告：[`scale/SCALE_REUSE_REPORT.md`](scale/SCALE_REUSE_REPORT.md)",
        f"- 清单：`scale/scale-manifest.json`；台账：`scale/scale-evidence-ledger.csv`",
        f"- 49 个大多不相交风险组；检查 {sum(1 for c in scale_result['checks'] if c['ok'])}/{len(scale_result['checks'])} 通过",
        '- 复用：拓扑/时轴/模式对照各只算一次；切片重放 1372 → 700 次。',
        '- 取消 seg-20：48 组已交付且全部复算通过，被取消组无半成品；补跑后 49/49 齐全。',
        '- 整批取消：前 4 组安全交付，其余列入 pending。',
        '',
        '## 独立复查任意一组',
        '',
        '```sh',
        'python3 -m linkweir.drill verify strait/groups/solo__ridge.json',
        'python3 -m linkweir.drill verify scale/groups/seg-20.json',
        'python3 -m linkweir --check=drill',
        '```',
        '',
    ]
    write_text(out_root / 'INDEX.md', '\n'.join(lines))


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog='python3 -m linkweir.drill',
        description='堰径物理风险组批量演练：逐组退出影响、首次掉线、替代承接与可复算证据')
    sub = parser.add_subparsers(dest='command', required=True)

    p_strait = sub.add_parser('strait', help='鹭峡三约束核验并生成报告')
    p_strait.add_argument('--out', default=str(DEFAULT_OUT / 'strait'))

    p_scale = sub.add_parser('scale', help='40+ 不相交风险组复用与取消演示')
    p_scale.add_argument('--out', default=str(DEFAULT_OUT / 'scale'))
    p_scale.add_argument('--groups', type=int, default=45)

    p_all = sub.add_parser('all', help='依次运行 strait 与 scale 并写索引')
    p_all.add_argument('--out', default=str(DEFAULT_OUT))

    p_run = sub.add_parser('run', help='从请求 JSON 运行任意批量演练')
    p_run.add_argument('--request', required=True)
    p_run.add_argument('--out', required=True)

    p_verify = sub.add_parser('verify', help='独立重算一份组级证据')
    p_verify.add_argument('artifact')

    args = parser.parse_args(argv)
    if args.command == 'strait':
        result = run_strait(args.out)
        return 1 if result['failed'] else 0
    if args.command == 'scale':
        result = run_scale(args.out, args.groups)
        return 1 if result['failed'] else 0
    if args.command == 'all':
        strait_result = run_strait(Path(args.out) / 'strait')
        scale_result = run_scale(Path(args.out) / 'scale')
        write_index(args.out, strait_result, scale_result)
        failed = strait_result['failed'] + scale_result['failed']
        print(f'[all] 完成，索引 {Path(args.out) / "INDEX.md"}；失败检查 {failed}')
        return 1 if failed else 0
    if args.command == 'run':
        return run_request(args.request, args.out)
    if args.command == 'verify':
        return run_verify(args.artifact)
    return 2


if __name__ == '__main__':
    sys.exit(main())
