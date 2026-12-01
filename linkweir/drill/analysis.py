"""单个风险组在一种约束下的逐段演练与影响归因。

计算完全复用既有引擎规约（``linkweir/minute-route-v1``）：

- 每个时间切片独立做优先顺序签发与容量预留；
- 组退出 = 组内全部有向线路在观察窗内置零；
- 对照侧使用同一时轴、同一约束环境但不含该组退出，
  因而“首次掉线”可以归因到本风险组的增量影响；
- 结果对象随完整快照与规格封存为内容寻址证据，可脱离整批独立复算。
"""

from .. import RULESET
from ..engine.clock import slices
from ..engine.delta import ticket_changes
from ..engine.replay import run_slice
from ..engine.topology import Topology
from ..domain.validation import InputError
from ..vault.canonical import digest
from ..vault.folder import IntegrityError
from .cancel import GroupCancelled, BatchCancelled  # noqa: F401  (re-exported for callers)
from .request import (ARTIFACT_KIND, RESULT_KIND, bindings_map, context_orders,
                      group_members, group_orders)

BLOCK_REASONS = {
    'unreachable': '无可达线路',
    'latency': '超出时延预算',
    'capacity': '剩余容量不足',
    'fixed_latency': '固定路径超时延',
    'fixed_capacity': '固定路径容量不足',
}


def ticket_brief(ticket):
    if ticket is None:
        return None
    return {
        'id': ticket['id'], 'status': ticket['status'], 'reason': ticket.get('reason'),
        'reason_label': BLOCK_REASONS.get(ticket.get('reason'), ticket.get('reason')),
        'delay': ticket.get('delay'), 'path': list(ticket.get('path', ())),
        'candidate': list(ticket.get('candidate', ())), 'limiters': list(ticket.get('limiters', ())),
        'headroom': ticket.get('headroom'), 'fixed': bool(ticket.get('fixed')),
        'tier': ticket['tier'], 'rate': ticket['rate'],
    }


def _ticket_by_id(tickets, demand_id):
    return next((ticket for ticket in tickets if ticket['id'] == demand_id), None)


def compute_reference(snapshot, spec, topology=None):
    """计算某约束模式下、不含被演练组的对照重放（同模式的所有组共享）。"""
    topo = topology or Topology(snapshot)
    bindings = bindings_map(spec)
    orders = context_orders(spec)
    axis = list(slices(spec['window'], snapshot['demands'], orders))
    rows = []
    for begin, end in axis:
        rows.append((begin, end, run_slice(topo, snapshot, orders, bindings, begin, end)))
    return {'axis': axis, 'rows': rows}


def _link_evidence(segment, span_ids):
    links = segment['links']
    return {span_id: links.get(span_id) for span_id in span_ids if span_id in links}


def _build_impact(snapshot, spec, segments):
    demands = {demand['id']: demand for demand in snapshot['demands']}
    group_id = spec['group']
    members = set(group_members(snapshot, group_id))

    timelines = {}
    for demand in snapshot['demands']:
        rows = []
        for seg in segments:
            drill = _ticket_by_id(seg['tickets'], demand['id'])
            if drill is None:
                continue  # 该需求在本切片未生效
            ref = _ticket_by_id(seg['reference_tickets'], demand['id'])
            rows.append({'start': seg['start'], 'end': seg['end'],
                         'reference': ticket_brief(ref), 'drill': ticket_brief(drill)})
        timelines[demand['id']] = rows

    first_drops = []
    takeovers = []
    reroutes = []
    ledger = {}

    def carry(span_id, demand_id, role, start, end):
        entry = ledger.setdefault(span_id, {'span': None, 'carriers': []})
        if entry['span'] is None:
            edge = next(edge for edge in snapshot['spans'] if edge['id'] == span_id)
            entry['span'] = {key: edge[key] for key in
                             ('id', 'source', 'target', 'capacity', 'delay', 'risks')}
        carrier = next((item for item in entry['carriers'] if item['demand_id'] == demand_id), None)
        if carrier is None:
            carrier = {'demand_id': demand_id, 'roles': [], 'segments': []}
            entry['carriers'].append(carrier)
        if role not in carrier['roles']:
            carrier['roles'].append(role)
        if {'start': start, 'end': end} not in carrier['segments']:
            carrier['segments'].append({'start': start, 'end': end})

    for demand in snapshot['demands']:
        demand_id = demand['id']
        timeline = timelines[demand_id]
        if not timeline:
            continue
        requirement = {key: demand[key] for key in
                       ('id', 'name', 'source', 'target', 'tier', 'rate', 'limit', 'start', 'end')}

        group_drop = next((row for row in timeline
                            if row['reference'] is not None
                            and row['reference']['status'] == 'routed'
                            and row['drill']['status'] == 'blocked'), None)
        any_block = next((row for row in timeline if row['drill']['status'] == 'blocked'), None)

        if group_drop is not None:
            index = timeline.index(group_drop)
            recovery = next((row for row in timeline[index + 1:]
                             if row['drill']['status'] == 'routed'), None)
            blocked_minutes = sum(row['end'] - row['start'] for row in timeline
                                  if row['drill']['status'] == 'blocked')
            drop_record = {
                'demand_id': demand_id,
                'requirement': requirement,
                'first_drop': {
                    'segment_start': group_drop['start'], 'segment_end': group_drop['end'],
                    'at_minute': group_drop['start'],
                    'reason': group_drop['drill']['reason'],
                    'reason_label': group_drop['drill']['reason_label'],
                    'candidate': group_drop['drill']['candidate'],
                    'limiters': group_drop['drill']['limiters'],
                    'reference_path': group_drop['reference']['path'],
                    'reference_delay': group_drop['reference']['delay'],
                },
                'earlier_drill_block': any_block is not None and any_block is not group_drop
                and any_block['start'] < group_drop['start'],
                'blocked_demand_minutes': blocked_minutes,
            }
            first_drops.append(drop_record)

            takeover = None
            if recovery is not None:
                seg = next(seg for seg in segments if seg['start'] == recovery['start']
                           and seg['end'] == recovery['end'])
                path = recovery['drill']['path']
                original = group_drop['reference']['path']
                new_spans = [span_id for span_id in path if span_id not in original]
                takeover = {
                    'segment_start': recovery['start'], 'segment_end': recovery['end'],
                    'at_minute': recovery['start'], 'delay': recovery['drill']['delay'],
                    'path': path, 'headroom': recovery['drill']['headroom'],
                    'original_path': original,
                    'alternative_spans': [span_id for span_id in path if span_id not in members],
                    'new_spans': new_spans,
                    'link_evidence': _link_evidence(seg, path),
                }
                for span_id in path:
                    carry(span_id, demand_id, 'takeover', recovery['start'], recovery['end'])
            else:
                last_blocked = [row for row in timeline if row['drill']['status'] == 'blocked'][-1]
                seg = next(seg for seg in segments if seg['start'] == last_blocked['start']
                           and seg['end'] == last_blocked['end'])
                takeover = {
                    'segment_start': None, 'segment_end': None, 'path': None,
                    'failure_reason': last_blocked['drill']['reason'],
                    'failure_reason_label': last_blocked['drill']['reason_label'],
                    'candidate': last_blocked['drill']['candidate'],
                    'limiters': last_blocked['drill']['limiters'],
                    'link_evidence': _link_evidence(seg, last_blocked['drill']['candidate']
                                                    or last_blocked['drill']['limiters']),
                }
            takeovers.append({'demand_id': demand_id, 'requirement': requirement, 'takeover': takeover})

        reroute_rows = [row for row in timeline
                        if row['reference'] is not None
                        and row['reference']['status'] == 'routed'
                        and row['drill']['status'] == 'routed'
                        and row['reference']['path'] != row['drill']['path']]
        if reroute_rows:
            first = reroute_rows[0]
            transitions = []
            for row in reroute_rows:
                path = row['drill']['path']
                transitions.append({
                    'start': row['start'], 'end': row['end'],
                    'from_path': row['reference']['path'], 'to_path': path,
                    'delay': row['drill']['delay'], 'headroom': row['drill']['headroom'],
                    'new_spans': [span_id for span_id in path
                                  if span_id not in row['reference']['path']],
                })
                seg = next(seg for seg in segments if seg['start'] == row['start']
                           and seg['end'] == row['end'])
                for span_id in path:
                    carry(span_id, demand_id, 'reroute', row['start'], row['end'])
            reroutes.append({
                'demand_id': demand_id, 'requirement': requirement,
                'original_path': first['reference']['path'],
                'takeover_path': first['drill']['path'],
                'alternative_spans': [span_id for span_id in first['drill']['path']
                                       if span_id not in members],
                'new_spans': [span_id for span_id in first['drill']['path']
                              if span_id not in first['reference']['path']],
                'transitions': transitions,
            })

    first_drops.sort(key=lambda item: (item['first_drop']['at_minute'], item['demand_id']))
    takeovers.sort(key=lambda item: item['demand_id'])
    reroutes.sort(key=lambda item: item['demand_id'])
    span_ledger = {span_id: ledger[span_id] for span_id in sorted(ledger)}

    status_minutes = {}
    blocked_minutes_total = 0
    for seg in segments:
        duration = seg['end'] - seg['start']
        for ticket in seg['tickets']:
            status_minutes[ticket['status']] = status_minutes.get(ticket['status'], 0) + duration
            if ticket['status'] == 'blocked':
                blocked_minutes_total += duration

    return {
        'first_drops': first_drops,
        'takeovers': takeovers,
        'reroutes': reroutes,
        'span_ledger': span_ledger,
        'dropped_demand_ids': [item['demand_id'] for item in first_drops],
        'takeover_demand_ids': [item['demand_id'] for item in takeovers
                                if item['takeover'].get('path')],
        'no_takeover_demand_ids': [item['demand_id'] for item in takeovers
                                   if item['takeover'].get('path') is None],
        'rerouted_demand_ids': [item['demand_id'] for item in reroutes],
        'alternative_span_ids': sorted(
            span_id for span_id, entry in span_ledger.items()
            if span_id not in members),
        'status_minutes': status_minutes,
        'blocked_demand_minutes': blocked_minutes_total,
    }


def analyze_group(snapshot, spec, *, topology=None, reference=None, token=None, on_segment=None):
    """执行单个组 × 模式演练，返回可封存的结果对象。"""
    topo = topology or Topology(snapshot)
    group_id = spec['group']
    if group_id not in topo.risks:
        raise InputError(f'风险组未登记：{group_id}')

    window = spec['window']
    members = group_members(snapshot, group_id)
    bindings = bindings_map(spec)
    context = context_orders(spec)
    outage_orders = group_orders(snapshot, group_id, window)
    drill_orders = context + outage_orders
    axis = list(slices(window, snapshot['demands'], drill_orders))

    if reference is not None:
        ref_axis = [row[:2] for row in reference['rows']]
        if ref_axis != axis:
            raise RuntimeError('共享对照的时轴与本组时轴不一致')
        ref_rows = reference['rows']
    else:
        ref = compute_reference(snapshot, spec, topology=topo)
        ref_rows = ref['rows']

    segments = []
    total = len(axis)
    for index, (begin, end) in enumerate(axis):
        if token is not None:
            token.check(group_id)
        if on_segment is not None:
            on_segment(index, total, begin, end)
        _, _, ref_slice = ref_rows[index]
        drill_slice = run_slice(topo, snapshot, drill_orders, bindings, begin, end)
        segments.append({
            'start': begin, 'end': end,
            'reference_tickets': ref_slice['tickets'],
            'tickets': drill_slice['tickets'],
            'links': drill_slice['links'],
            'changes': ticket_changes(ref_slice, drill_slice),
        })

    impact = _build_impact(snapshot, spec, segments)
    extra = spec.get('extra')
    overlap = extra is not None and extra['span'] in members
    return {
        'kind': RESULT_KIND,
        'ruleset': RULESET,
        'scenario': {
            'snapshot_id': digest(snapshot),
            'snapshot_name': snapshot['name'],
            'window': dict(window),
            'mode': spec['mode'],
            'mode_label': {'solo': '仅演练该风险组', 'extra': '叠加半程退出的额外线路',
                           'plan': '叠加原定检修仍在执行'}[spec['mode']],
            'group': {'id': group_id, 'members': members},
            'extra': dict(extra) if extra else None,
            'extra_overlaps_group': overlap,
            'base_plan_name': (spec.get('plan') or {}).get('name'),
            'context_orders': context,
            'group_orders': outage_orders,
            'axis': [[begin, end] for begin, end in axis],
        },
        'summary': {
            'segments': total,
            'first_drop_count': len(impact['first_drops']),
            'dropped_demand_ids': impact['dropped_demand_ids'],
            'takeover_count': len(impact['takeover_demand_ids']),
            'takeover_demand_ids': impact['takeover_demand_ids'],
            'no_takeover_demand_ids': impact['no_takeover_demand_ids'],
            'rerouted_count': len(impact['reroutes']),
            'rerouted_demand_ids': impact['rerouted_demand_ids'],
            'alternative_span_ids': impact['alternative_span_ids'],
            'status_minutes': impact['status_minutes'],
            'blocked_demand_minutes': impact['blocked_demand_minutes'],
        },
        'impact': impact,
        'segments': segments,
    }


def make_artifact(snapshot, spec, result):
    content = {
        'kind': ARTIFACT_KIND,
        'ruleset': RULESET,
        'snapshot_id': digest(snapshot),
        'snapshot': snapshot,
        'drill': spec,
        'result': result,
        'result_hash': digest(result),
    }
    return {'id': digest(content), **content}


def verify_artifact(artifact):
    """按档案内快照与规格用当前规约重算并比对摘要；返回核验结论。"""
    if not isinstance(artifact, dict) or artifact.get('kind') != ARTIFACT_KIND:
        raise IntegrityError('批量演练证据类型不兼容')
    if artifact.get('ruleset') != RULESET:
        raise IntegrityError('此批量演练证据使用不同计算规约')
    try:
        snapshot = artifact['snapshot']
        spec = artifact['drill']
        result_hash = artifact['result_hash']
        expected_id = digest({key: value for key, value in artifact.items() if key != 'id'})
    except (KeyError, TypeError, ValueError) as exc:
        raise IntegrityError('批量演练证据结构不完整') from exc
    if artifact.get('id') != expected_id:
        raise IntegrityError('批量演练证据标识与内容摘要不一致')
    if digest(snapshot) != artifact.get('snapshot_id'):
        raise IntegrityError('证据内嵌拓扑摘要不匹配')
    recomputed = analyze_group(snapshot, spec)
    if digest(recomputed) != result_hash:
        raise IntegrityError('按证据内输入重算的批量演练结果与封存摘要不同')
    if recomputed != artifact.get('result'):
        raise IntegrityError('批量演练结果内容与重算结果不一致')
    return {'id': artifact['id'], 'result_hash': result_hash, 'verified': True,
            'mode': spec.get('mode'), 'group': spec.get('group')}
