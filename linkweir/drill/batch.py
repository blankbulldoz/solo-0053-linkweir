"""批量风险组演练编排。

复用的工作（相对于每组都完整重放）：

1. 拓扑图与风险组映射只构造一次；
2. 规范化快照与内容摘要只计算一次；
3. 每种约束模式的事件时轴与“不含本组”的对照重放只做一次，
   同模式下的所有组共享同一份对照；
4. 每个组仍独立完成自己的逐段重放、归因与内容寻址封存，
   因此任一组的结果文件都能脱离整批单独复查。

发布策略：每个组算完并生成证据标识后立即通过 ``sink`` 发布
（HTTP 层写入内容寻址 vault，CLI 层原子写单组 JSON）。
取消时，已发布的组完整可验；在途组不发布任何半成品。
"""

import time

from ..vault.canonical import digest
from .analysis import analyze_group, compute_reference, make_artifact
from .cancel import BatchCancelled, GroupCancelled, CancelToken  # noqa: F401
from .request import BATCH_KIND, MODES, drill_spec, read_drill_request


def _compact_summary(result):
    summary = result['summary']
    impact = result['impact']
    takeover_by_demand = {item['demand_id']: item['takeover'] for item in impact['takeovers']}
    return {
        'segments': summary['segments'],
        'first_drop_count': summary['first_drop_count'],
        'dropped_demand_ids': summary['dropped_demand_ids'],
        'takeover_count': summary['takeover_count'],
        'no_takeover_demand_ids': summary['no_takeover_demand_ids'],
        'rerouted_count': summary['rerouted_count'],
        'rerouted_demand_ids': summary['rerouted_demand_ids'],
        'alternative_span_ids': summary['alternative_span_ids'],
        'blocked_demand_minutes': summary['blocked_demand_minutes'],
        'first_drops': [
            {'demand_id': item['demand_id'],
             'demand_name': item['requirement']['name'],
             'at_minute': item['first_drop']['at_minute'],
             'reason': item['first_drop']['reason'],
             'reason_label': item['first_drop']['reason_label'],
             'reference_path': item['first_drop']['reference_path'],
             'takeover_path': (takeover_by_demand[item['demand_id']].get('path')
                               if item['demand_id'] in takeover_by_demand else None)}
            for item in impact['first_drops']
        ],
    }


def run_drill_batch(snapshot, payload, *, token=None, sink=None, progress=None):
    """按请求执行整批演练。

    ``payload`` 为未经规范化的请求对象（与 HTTP/CLI 入参一致）；
    ``sink(artifact)`` 在每组完成后被调用，负责持久化；
    ``progress(event)`` 接收组开始与切片进度事件。
    返回不含完整证据体的批量报告（证据已由 sink 发布）。
    """
    started = time.perf_counter()
    request = read_drill_request(payload, snapshot)
    modes = list(request['modes'])
    groups = list(request['groups'])
    token = token or CancelToken()

    topology_started = time.perf_counter()
    from ..engine.topology import Topology
    topo = Topology(snapshot)
    topology_ms = (time.perf_counter() - topology_started) * 1000

    # 每种模式只做一次对照重放与时轴构造——这是批量中最大的共享项。
    references = {}
    reference_ms = {}
    reference_slice_runs = 0
    for mode in modes:
        spec = drill_spec(request, mode, groups[0])
        begun = time.perf_counter()
        reference = compute_reference(snapshot, spec, topology=topo)
        references[mode] = reference
        reference_ms[mode] = (time.perf_counter() - begun) * 1000
        reference_slice_runs += len(reference['rows'])

    items = []
    cancelled_items = []
    pending = []
    group_ms = {}
    group_runs = 0
    slice_runs = reference_slice_runs
    global_stopped = False
    total = len(modes) * len(groups)
    ordinal = 0

    def emit(event):
        if progress is not None:
            progress(event)

    for mode in modes:
        for group in groups:
            ordinal += 1
            key = f'{mode}:{group}'
            try:
                token.check()
            except BatchCancelled as exc:
                global_stopped = True
                cancelled_items.append({'mode': mode, 'group': group, 'status': 'cancelled',
                                        'reason': str(exc)})
                done_keys = {f"{item['mode']}:{item['group']}" for item in items}
                pending = [f'{m}:{g}' for m in modes for g in groups
                           if f'{m}:{g}' not in done_keys]
                emit({'type': 'batch-cancelled', 'mode': mode, 'group': group, 'ordinal': ordinal})
                break

            emit({'type': 'group-start', 'mode': mode, 'group': group,
                  'ordinal': ordinal, 'total': total})
            spec = drill_spec(request, mode, group)
            begun = time.perf_counter()

            def on_segment(index, count, begin, end, _mode=mode, _group=group):
                emit({'type': 'segment', 'mode': _mode, 'group': _group,
                      'index': index, 'total': count, 'start': begin, 'end': end})

            try:
                result = analyze_group(snapshot, spec, topology=topo,
                                        reference=references[mode], token=token,
                                        on_segment=on_segment)
            except GroupCancelled as exc:
                group_ms[key] = (time.perf_counter() - begun) * 1000
                cancelled_items.append({'mode': mode, 'group': group, 'status': 'cancelled',
                                        'reason': str(exc), 'cancelled_group': exc.group})
                emit({'type': 'group-cancelled', 'mode': mode, 'group': group})
                continue
            except BatchCancelled as exc:
                group_ms[key] = (time.perf_counter() - begun) * 1000
                global_stopped = True
                cancelled_items.append({'mode': mode, 'group': group, 'status': 'cancelled',
                                        'reason': str(exc)})
                done_keys = {f"{item['mode']}:{item['group']}" for item in items}
                pending = [f'{m}:{g}' for m in modes for g in groups
                           if f'{m}:{g}' not in done_keys]
                emit({'type': 'batch-cancelled', 'mode': mode, 'group': group})
                break

            artifact = make_artifact(snapshot, spec, result)
            if sink is not None:
                sink(artifact)
            group_ms[key] = (time.perf_counter() - begun) * 1000
            group_runs += 1
            slice_runs += result['summary']['segments']
            item = {
                'mode': mode, 'mode_label': result['scenario']['mode_label'],
                'group': group, 'members': result['scenario']['group']['members'],
                'status': 'completed', 'id': artifact['id'],
                'result_hash': artifact['result_hash'],
                'artifact_kind': artifact['kind'],
                'summary': _compact_summary(result),
                'elapsed_ms': round(group_ms[key], 3),
            }
            items.append(item)
            emit({'type': 'group-done', 'mode': mode, 'group': group,
                  'id': artifact['id'], 'elapsed_ms': item['elapsed_ms']})
        if global_stopped:
            break

    wall_ms = (time.perf_counter() - started) * 1000
    if global_stopped:
        status = 'cancelled'
    elif cancelled_items:
        status = 'completed_with_cancelled_groups'
    else:
        status = 'completed'

    request_echo = {
        'window': request['window'],
        'modes': list(modes),
        'groups': list(groups),
        'extra': request['extra'],
        'base_plan': None if request['plan'] is None else {
            'name': request['plan']['name'], 'window': request['plan']['window'],
            'orders': request['plan']['orders'], 'bindings': request['plan']['bindings'],
        },
    }
    return {
        'kind': BATCH_KIND,
        'ruleset': 'linkweir/minute-route-v1',
        'status': status,
        'snapshot_id': digest(snapshot),
        'snapshot_name': snapshot['name'],
        'request': request_echo,
        'items': items,
        'cancelled': cancelled_items,
        'pending': pending,
        'reuse': {
            'topology_builds': 1,
            'topology_ms': round(topology_ms, 3),
            'reference_replays': len(modes),
            'reference_ms': {mode: round(ms, 3) for mode, ms in reference_ms.items()},
            'reference_slice_runs': reference_slice_runs,
            'group_runs': group_runs,
            'group_slice_runs': slice_runs - reference_slice_runs,
            'total_slice_runs': slice_runs,
            'group_ms': {key: round(ms, 3) for key, ms in group_ms.items()},
            'wall_ms': round(wall_ms, 3),
        },
    }
