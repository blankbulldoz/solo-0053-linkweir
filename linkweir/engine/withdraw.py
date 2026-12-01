"""撤单试算（withdrawal trial）。

给定观察时轴上的某一段、该段一张被阻断的需求票，以及该段在场且允许撤回的
检修作业，穷举满足「撤回后该需求在同一套优先签发语义下重新承载」的最小撤回
集合，并返回全部同样大小的集合，供逐集合回查。

核心约束：本模块不做「只看目标当前路径」的局部判断。每一个候选集合都通过
``run_slice`` 完整重放当段——金级先于银级、银级先于批量、同级按需求 ID 排序，
高等级需求撤回后可能改道并抢占目标所需余量（非单调），因此成功集合对包含关系
并不单调，搜索按基数分层、完整枚举该层全部集合，遇到第一个成功层即得到最小
基数并收齐该层全部集合。

剪枝的可靠性来自时延可行闭包（见 :func:`relevance_closure`）：对目标及所有
先于目标签发的需求，枚举其在拓扑上、时延预算内的全部简单路径，取并集得到
``relevant_spans``。任何作业只要其线路不在该闭包内，就不可能出现在这些需求
的任何获准路径上；撤回它只会改变闭包外线路的容量，而闭包内各需求的获准
状态与路径由归纳保持不变（容量按优先顺序逐票消耗，而每张获准票的路径都落在
闭包内）。因此最小成功集合不可能包含这类「远离通路」的作业，剪枝不遗漏任何
最小集合。该论证同样覆盖高等级业务因撤单而重新选路的情形：闭包按「任意
时延可行路径」保守构造，而不是按当前选中路径构造。
"""

from itertools import combinations
from math import comb

from ..domain.demand import demand_order
from ..domain.interval import active
from .replay import run_slice
from .topology import Topology

# 与 engine/clock.slices 相同的边界构造，避免循环导入。
from ..engine.clock import slices


def priority_prefix(snapshot, target_id):
    """返回当段生效需求中，按签发顺序排在目标之前（含目标）的需求列表。"""
    ordered = sorted(snapshot['demands'], key=demand_order)
    ids = [demand['id'] for demand in ordered]
    if target_id not in ids:
        raise KeyError(target_id)
    return ordered[: ids.index(target_id) + 1]


def latency_feasible_spans(topology, demand):
    """枚举需求在时延上限内所有简单源宿路径覆盖的线路集合。

    只使用拓扑固有方向与时延，与维护限额无关，因此是对「可能被选中的路径」
    的保守上界。
    """
    budget = demand['limit']
    covered = set()
    source, target = demand['source'], demand['target']

    def walk(site, visited, path, delay):
        if delay > budget:
            return
        if site == target:
            covered.update(path)
            return
        for edge in topology.adjacency.get(site, ()):
            nxt = edge['target']
            if nxt in visited:
                continue
            walk(nxt, visited | {nxt}, (*path, edge['id']), delay + edge['delay'])

    walk(source, {source}, (), 0)
    return covered


def relevance_closure(snapshot, target_id):
    """目标及其全部前置高优先级需求的时延可行线路并集。"""
    topology = Topology(snapshot)
    prefix = priority_prefix(snapshot, target_id)
    per_demand = {}
    union = set()
    for demand in prefix:
        spans = latency_feasible_spans(topology, demand)
        per_demand[demand['id']] = sorted(spans)
        union.update(spans)
    return {'spans': sorted(union), 'per_demand': per_demand,
            'prefix': [demand['id'] for demand in prefix]}


def segment_bounds(plan, snapshot, segment_start):
    """定位 segment_start 对应的切片半开区间；不存在则返回 None。"""
    for start, end in slices(plan['window'], snapshot['demands'], plan['orders']):
        if start == segment_start:
            return start, end
    return None


def active_orders(plan, begin):
    """当段在场作业，保持草案规范化后的（开始, 结束, ID）顺序。"""
    return [order for order in plan['orders'] if active(order, begin)]


def evaluate_withdrawals(snapshot, plan, begin, end, dropped):
    """以撤回集合 dropped（作业 ID 集合）重放当段，返回切片结果。"""
    topology = Topology(snapshot)
    dropped = set(dropped)
    orders = [order for order in active_orders(plan, begin) if order['id'] not in dropped]
    bindings = {item['demand']: item['path'] for item in plan['bindings']}
    return run_slice(topology, snapshot, orders, bindings, begin, end)


def target_ticket(slice_result, target_id):
    for ticket in slice_result['tickets']:
        if ticket['id'] == target_id:
            return ticket
    return None


def _ticket_brief(ticket):
    if ticket is None:
        return None
    return {
        'id': ticket['id'], 'status': ticket['status'], 'reason': ticket.get('reason'),
        'delay': ticket.get('delay'), 'path': list(ticket.get('path') or []),
        'candidate': list(ticket.get('candidate') or []),
        'limiters': list(ticket.get('limiters') or []),
        'headroom': ticket.get('headroom'), 'tier': ticket['tier'],
        'rate': ticket['rate'], 'fixed': ticket.get('fixed', False),
    }


def _interactions(current, candidate, prefix_ids):
    """找出高优先级（含目标）需求相对当段现状的改道/状态变化。"""
    before = {ticket['id']: ticket for ticket in current['tickets']}
    after = {ticket['id']: ticket for ticket in candidate['tickets']}
    notes = []
    for demand_id in prefix_ids:
        old, new = before.get(demand_id), after.get(demand_id)
        if old is None or new is None:
            continue
        if old['path'] != new['path'] or old['status'] != new['status']:
            notes.append({
                'id': demand_id,
                'before_status': old['status'], 'after_status': new['status'],
                'from_path': list(old.get('path') or []), 'to_path': list(new.get('path') or []),
                'rerouted': old['path'] != new['path'],
                'restored': old['status'] == 'blocked' and new['status'] == 'routed',
                'lost': old['status'] == 'routed' and new['status'] == 'blocked',
            })
    return notes


def _link_rows(slice_result):
    return {ident: dict(row) for ident, row in slice_result['links'].items()}


def withdraw_trial(snapshot, plan, segment_start, target_id, allowed_ids=None,
                  crosscheck_limit=16):
    """执行撤单试算。

    参数
    ----
    snapshot: 规范化拓扑
    plan: 规范化草案
    segment_start: 观察时轴切片起点（分钟）
    target_id: 阻断票对应的需求 ID
    allowed_ids: 允许撤回的在场作业 ID 白名单；None 表示全部在场作业
    crosscheck_limit: 允许时对全部候选做一次无剪枝分层交叉核验的规模上限

    返回可直接 JSON 序列化的试算报告。
    """
    bounds = segment_bounds(plan, snapshot, segment_start)
    if bounds is None:
        raise ValueError(f'观察时轴上没有起点为 {segment_start} 的时间段')
    begin, end = bounds

    demands_by_id = {d['id']: d for d in snapshot['demands']}
    if target_id not in demands_by_id:
        raise ValueError(f'拓扑中没有需求 {target_id}')
    target_demand = demands_by_id[target_id]
    if not active(target_demand, begin):
        raise ValueError(f'需求 {target_id} 在 {begin}–{end} 分钟不生效')

    present = active_orders(plan, begin)
    present_ids = [order['id'] for order in present]
    if allowed_ids is not None:
        requested = list(dict.fromkeys(allowed_ids))
        unknown = [oid for oid in requested if oid not in present_ids]
        if unknown:
            raise ValueError('允许撤回清单包含当段不在场的作业：' + '、'.join(unknown))
        allowed_set = set(requested)
        candidate_orders = [o for o in present if o['id'] in allowed_set]
    else:
        allowed_set = set(present_ids)
        candidate_orders = list(present)
    # 候选的规范顺序始终取草案规范化顺序，与请求中 ID 的排列无关。
    allowed_canonical = [order['id'] for order in candidate_orders]

    closure = relevance_closure(snapshot, target_id)
    closure_spans = set(closure['spans'])
    prefix_ids = closure['prefix']

    candidate = []
    distant = []
    for order in candidate_orders:
        is_relevant = order['span'] in closure_spans
        item = {
            'id': order['id'], 'name': order['name'], 'span': order['span'],
            'cap': order['cap'], 'start': order['start'], 'end': order['end'],
            'relevant': is_relevant,
            'closure_demands': [did for did, spans in closure['per_demand'].items()
                                if order['span'] in spans],
        }
        candidate.append(item)
        if not is_relevant:
            distant.append({**item, 'reason': (
                f"线路 {order['span']} 不在目标 {target_id} 及前置签发需求 "
                f"{'、'.join(prefix_ids)} 的任何时延可行路径闭包内；"
                '撤回它不可能改变这些需求的获准选路或目标余量')})
    relevant_orders = [item for item in candidate if item['relevant']]
    relevant_ids = [item['id'] for item in relevant_orders]

    current = evaluate_withdrawals(snapshot, plan, begin, end, ())
    current_target = target_ticket(current, target_id)
    current_brief = _ticket_brief(current_target)

    # 分层枚举（仅闭包内候选）。层 0 为空撤回。
    layer_log = []
    probes = []
    solution_sets = []
    minimum = None
    performed = 0

    def run_set(order_ids):
        nonlocal performed
        performed += 1
        result = evaluate_withdrawals(snapshot, plan, begin, end, order_ids)
        ticket = target_ticket(result, target_id)
        notes = _interactions(current, result, prefix_ids)
        return result, ticket, notes

    # 层 0
    performed += 1
    layer_log.append({'size': 0, 'subsets': [{'orders': [], 'restored': current_target['status'] == 'routed'}]})
    if current_target['status'] == 'routed':
        minimum = 0
        solution_sets.append(_set_report(
            0, [], current, current_target, [], prefix_ids))

    if minimum is None:
        for size in range(1, len(relevant_ids) + 1):
            layer_hits = []
            subset_log = []
            for combo in combinations(relevant_ids, size):
                order_ids = list(combo)
                result, ticket, notes = run_set(order_ids)
                restored = ticket['status'] == 'routed'
                subset_log.append({
                    'orders': order_ids, 'restored': restored,
                    'target_status': ticket['status'],
                    'target_reason': ticket.get('reason'),
                    'target_limiters': list(ticket.get('limiters') or []),
                    'target_path': list(ticket.get('path') or []),
                    'interactions': notes,
                })
                if size == 1:
                    probes.append(_probe_report(order_ids, result, ticket, notes))
                if restored:
                    layer_hits.append(_set_report(
                        len(layer_hits), order_ids, result, ticket, notes, prefix_ids))
            layer_log.append({'size': size, 'subsets': subset_log})
            if layer_hits:
                minimum = size
                solution_sets = layer_hits
                break

    if minimum is None:
        minimum = None  # 即使撤回全部闭包内作业也无法恢复（理论上撤回全部在场作业等价于无维护重放）

    # 剪枝节省统计：朴素分层搜索对全部允许候选逐层复跑到最小层。
    n_all = len(candidate_orders)
    n_rel = len(relevant_ids)
    k_layer = minimum if minimum is not None else n_rel
    naive_replays = sum(_comb(n_all, j) for j in range(0, k_layer + 1))
    pruned_replays = 1 + sum(_comb(n_rel, j) for j in range(1, k_layer + 1)) if minimum is not None else performed
    saved = max(0, naive_replays - pruned_replays)

    pruning = {
        'method': 'latency-feasible-closure',
        'closure_spans': closure['spans'],
        'closure_by_demand': closure['per_demand'],
        'priority_prefix': prefix_ids,
        'candidate_total': n_all,
        'relevant_count': n_rel,
        'distant_count': len(distant),
        'distant_orders': distant,
        'naive_replays': naive_replays,
        'performed_replays': performed,
        'pruned_layer_replays': pruned_replays,
        'saved_replays': saved,
        'certificate': (
            '闭包取目标及全部前置需求在各自时延上限内所有简单路径的线路并集；'
            '闭包外作业的限额变化不进入任何前置需求的获准路径，按优先签发顺序归纳，'
            '这些作业的撤回不改变目标票结果，故最小集合必全部由闭包内作业组成。'),
    }

    # 无剪枝交叉核验（小规模时）：对全部允许候选枚举到同一层，比对最小集合。
    certification = None
    if minimum == 0:
        certification = {
            'method': 'already-carried', 'full_replays': 1, 'match': True,
            'pruned_minimum_sets': [[]], 'full_minimum_sets': [[]],
        }
    elif minimum is not None and n_all <= crosscheck_limit:
        full_hits = []
        full_count = 1  # 层 0
        for size in range(1, minimum + 1):
            for combo in combinations(allowed_canonical, size):
                full_count += 1
                result = evaluate_withdrawals(snapshot, plan, begin, end, combo)
                ticket = target_ticket(result, target_id)
                if ticket['status'] == 'routed':
                    full_hits.append(list(combo))
        # 集合相等与 ID 排列顺序无关；报告内 orders 统一采用规范枚举顺序。
        pruned_keys = {frozenset(s['orders']) for s in solution_sets}
        full_keys = {frozenset(w) for w in full_hits}
        certification = {
            'method': 'exhaustive-layer-crosscheck',
            'full_replays': full_count,
            'match': pruned_keys == full_keys,
            'pruned_minimum_sets': [sorted(k) for k in sorted(pruned_keys, key=lambda w: sorted(w))],
            'full_minimum_sets': [sorted(k) for k in sorted(full_keys, key=lambda w: sorted(w))],
        }
        if not certification['match']:
            # 闭包论证或实现有误时绝不静默返回剪枝结果。
            raise RuntimeError('撤单试算剪枝交叉核验不一致')

    # 在场但不允许撤回的作业（白名单外）始终保留。
    retained = [
        {'id': order['id'], 'name': order['name'], 'span': order['span'], 'cap': order['cap']}
        for order in present if order['id'] not in allowed_set
    ]

    return {
        'ruleset': 'linkweir/withdraw-trial-v1',
        'segment': {'start': begin, 'end': end},
        'target': {
            'id': target_id, 'name': target_demand.get('name', target_id),
            'tier': target_demand['tier'], 'rate': target_demand['rate'],
            'limit': target_demand['limit'], 'source': target_demand['source'],
            'target_site': target_demand['target'],
            'current': current_brief,
            'already_carried': current_target['status'] == 'routed',
        },
        'present_orders': candidate,
        'retained_orders': retained,
        'pruning': pruning,
        'minimum': minimum,
        'sets': solution_sets,
        'singleton_probes': probes,
        'search_log': layer_log,
        'certification': certification,
        'binding_count': len(plan['bindings']),
    }


def evaluate_set(snapshot, plan, segment_start, target_id, order_ids):
    """任意撤回集合的逐集合回查：返回完整当段重放与交互对照。"""
    bounds = segment_bounds(plan, snapshot, segment_start)
    if bounds is None:
        raise ValueError(f'观察时轴上没有起点为 {segment_start} 的时间段')
    begin, end = bounds
    demands_by_id = {d['id']: d for d in snapshot['demands']}
    if target_id not in demands_by_id:
        raise ValueError(f'拓扑中没有需求 {target_id}')
    present_ids = {o['id'] for o in active_orders(plan, begin)}
    unknown = [oid for oid in order_ids if oid not in present_ids]
    if unknown:
        raise ValueError('撤回集合包含当段不在场的作业：' + '、'.join(unknown))
    if len(set(order_ids)) != len(order_ids):
        raise ValueError('撤回集合中作业 ID 重复')

    closure = relevance_closure(snapshot, target_id)
    current = evaluate_withdrawals(snapshot, plan, begin, end, ())
    result = evaluate_withdrawals(snapshot, plan, begin, end, order_ids)
    target_ticket_after = target_ticket(result, target_id)
    notes = _interactions(current, result, closure['prefix'])
    return {
        'ruleset': 'linkweir/withdraw-evaluate-v1',
        'segment': {'start': begin, 'end': end},
        'target_id': target_id,
        'withdrawals': list(order_ids),
        'restored': target_ticket_after['status'] == 'routed',
        'target_before': _ticket_brief(target_ticket(current, target_id)),
        'target_after': _ticket_brief(target_ticket_after),
        'interactions': notes,
        'replay': {'start': result['start'], 'end': result['end'],
                   'tickets': [_ticket_brief(t) for t in result['tickets']],
                   'links': _link_rows(result)},
        'current_replay': {'tickets': [_ticket_brief(t) for t in current['tickets']],
                           'links': _link_rows(current)},
    }


def _set_report(index, order_ids, result, target_ticket, notes, prefix_ids):
    return {
        'index': index,
        'orders': list(order_ids),
        'size': len(order_ids),
        'restored': target_ticket['status'] == 'routed',
        'target': _ticket_brief(target_ticket),
        'interactions': notes,
        'replay': {
            'start': result['start'], 'end': result['end'],
            'tickets': [_ticket_brief(t) for t in result['tickets']],
            'links': _link_rows(result),
        },
    }


def _probe_report(order_ids, result, ticket, notes):
    high_effects = [n for n in notes if n['id'] != ticket['id'] and (n['rerouted'] or n['lost'] or n['restored'])]
    return {
        'orders': list(order_ids),
        'restored': ticket['status'] == 'routed',
        'target_blocked': ticket['status'] != 'routed',
        'target': _ticket_brief(ticket),
        'interactions': notes,
        'high_priority_effects': high_effects,
        # 陷阱探针：撤回该作业释放了某条前置高等级需求改道，而目标仍未恢复。
        'reroute_trap': ticket['status'] != 'routed' and any(
            n['rerouted'] for n in high_effects),
    }


def _comb(n, k):
    if k < 0 or k > n:
        return 0
    return comb(n, k)
