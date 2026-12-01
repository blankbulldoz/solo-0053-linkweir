"""增容提案选案引擎。

输入是已校验的拓扑、原检修草案与离散增容提案。对每条候选线路的每个升级档
（以及“不升级、保留现容量、零费用”的锚点）做笛卡尔组合，所有组合都复用
既有逐段重放（原检修限额叠加、高等级先分配、同等级按需求 ID、路径按时延/
跳数/线路序列排序），然后按以下次序给出结论：

1. 主目标：金级阻断需求分钟最小；
2. 同效方案在（费用、新增改道分钟）上的 Pareto 权衡前沿；
3. 采购视角的价位跳变清单与扩搜建议；
4. 单线独立增容收益——单线收益为零不代表该线在联合提案中没有作用。

本模块只做纯计算，HTTP/CLI 与浏览器复核都调用同一套函数。
"""
import hashlib
import json
import math
from collections import Counter

from ..domain.proposal import selection_levels
from .clock import slices
from .route import shortest
from .replay import run_slice
from .topology import Topology

JUMP_RATIO = 1.8
MAX_EVALUATED = 50_000


def fingerprint(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _replay(snapshot, plan, topology=None, boundaries=None):
    """跑施加原检修与固定路径的那一侧逐段重放，段边界与 simulate 完全一致。

    大批量组合搜索时可复用同一个 topology（容量按组合改写）与预计算边界，
    避免每组重新建图和切轴。
    """
    if topology is None:
        topology = Topology(snapshot)
    if boundaries is None:
        boundaries = list(slices(plan['window'], snapshot['demands'], plan['orders']))
    bindings = {item['demand']: item['path'] for item in plan['bindings']}
    return [run_slice(topology, snapshot, plan['orders'], bindings, start, end)
            for start, end in boundaries]


def _rehearsal_rows(snapshot, plan):
    return _replay(snapshot, plan)


def _ticket_index(rows):
    return {(index, ticket['id']): ticket for index, row in enumerate(rows) for ticket in row['tickets']}


def _aggregate(rows, reference):
    """汇总金级阻断与相对不增容基线的新增改道/恢复/连带阻断分钟。"""
    blocked_by_tier = Counter()
    status_minutes = Counter()
    reroute_minutes = 0
    restored_minutes = 0
    new_blocked_minutes = 0
    rerouted_demands = set()
    gold_blocked = 0
    gold_restored = 0

    for index, row in enumerate(rows):
        duration = row['end'] - row['start']
        for ticket in row['tickets']:
            status_minutes[ticket['status']] += duration
            if ticket['status'] == 'blocked':
                blocked_by_tier[ticket['tier']] += duration
                if ticket['tier'] == 'gold':
                    gold_blocked += duration
            if reference is None:
                continue
            before = reference.get((index, ticket['id']))
            if before is None:
                continue
            if before['status'] == 'blocked' and ticket['status'] == 'routed':
                restored_minutes += duration
                if ticket['tier'] == 'gold':
                    gold_restored += duration
            elif before['status'] == 'routed' and ticket['status'] == 'blocked':
                new_blocked_minutes += duration
            elif (before['status'] == 'routed' and ticket['status'] == 'routed'
                  and tuple(before['path']) != tuple(ticket['path'])):
                reroute_minutes += duration
                rerouted_demands.add(ticket['id'])

    return {
        'gold_blocked_minutes': gold_blocked,
        'blocked_by_tier': dict(blocked_by_tier),
        'status_minutes': dict(status_minutes),
        'reroute_minutes': reroute_minutes,
        'restored_minutes': restored_minutes,
        'gold_restored_minutes': gold_restored,
        'new_blocked_minutes': new_blocked_minutes,
        'rerouted_demands': sorted(rerouted_demands),
    }


def _upgraded_snapshot(snapshot, levels):
    """用升级后容量构造轻量拓扑视图（只复制线路字典，不改原始输入）。"""
    spans = [dict(edge) for edge in snapshot['spans']]
    by_id = {edge['id']: edge for edge in spans}
    for span_id, capacity in levels.items():
        by_id[span_id]['capacity'] = capacity
    return {'version': snapshot.get('version', 1), 'spans': spans, 'demands': snapshot['demands']}


def _combo_menu(proposal):
    # 每个候选的第 0 个选择是“不升级”锚点：现容量、零费用。
    return [[None, *candidate['tiers']] for candidate in proposal['candidates']]


def _iter_combos(menus, budget):
    """带预算剪枝的离散组合枚举；费用非负，超预算分支整枝跳过。"""
    picked = []

    def recurse(depth, cost):
        if depth == len(menus):
            yield tuple(picked)
            return
        for choice in menus[depth]:
            extra = 0 if choice is None else choice['cost']
            if cost + extra > budget:
                continue
            picked.append(choice)
            yield from recurse(depth + 1, cost + extra)
            picked.pop()

    yield from recurse(0, 0)


def route_audit(snapshot):
    """静态路径资格审计：找出容量足够但端到端时延不合格的“更宽路线”。"""
    topology = Topology(snapshot)
    audits = []
    for demand in snapshot['demands']:
        fast = shortest(topology, demand['source'], demand['target'], lambda ident: True)
        capacity_ok = shortest(topology, demand['source'], demand['target'],
                                lambda ident: topology.spans[ident]['capacity'] >= demand['rate'])
        item = {
            'demand': demand['id'], 'name': demand.get('name', demand['id']),
            'tier': demand['tier'], 'rate': demand['rate'], 'limit': demand['limit'],
            'delay_shortest': _path_view(fast) if fast else None,
            'capacity_feasible': _path_view(capacity_ok) if capacity_ok else None,
            'delay_feasible': bool(fast and fast[0] <= demand['limit']),
            'bottleneck_spans': [],
            'latency_ineligible_route': None,
        }
        if fast:
            _, path = fast
            item['bottleneck_spans'] = [
                edge_id for edge_id in path
                if topology.spans[edge_id]['capacity'] < demand['rate']
            ]
        if capacity_ok and capacity_ok[0] > demand['limit']:
            delay, path = capacity_ok
            item['latency_ineligible_route'] = {
                'delay': delay, 'limit': demand['limit'], 'excess': delay - demand['limit'],
                'path': list(path),
            }
        audits.append(item)
    return audits


def _path_view(found):
    delay, path = found
    return {'delay': delay, 'path': list(path)}


def _solo_effects(snapshot, plan, proposal, baseline_gold):
    """每条候选线路单独升每一档的金级收益——用于暴露串联互补与零收益必需件。"""
    effects = []
    for candidate in proposal['candidates']:
        span_id = candidate['span']
        for tier in candidate['tiers']:
            rows = _rehearsal_rows(_upgraded_snapshot(snapshot, {span_id: tier['capacity']}), plan)
            metrics = _aggregate(rows, None)
            effects.append({
                'span': span_id,
                'span_label': candidate.get('label', span_id),
                'tier': tier['id'],
                'tier_label': tier.get('label', tier['id']),
                'capacity': tier['capacity'],
                'cost': tier['cost'],
                'within_budget': tier['cost'] <= proposal['budget'],
                'gold_blocked_minutes': metrics['gold_blocked_minutes'],
                'benefit_minutes': baseline_gold - metrics['gold_blocked_minutes'],
            })
    return effects


def _marginal_unit(lower, upper):
    delta_cap = upper['capacity'] - lower['capacity']
    if delta_cap <= 0:
        return None
    return (upper['cost'] - lower['cost']) / delta_cap


def _price_watch(proposal, snapshot, audits, solo, frontier):
    """相邻离散档之间的边际单价跳变；标注是否值得为采购扩大候选搜索。"""
    spans = {edge['id']: edge for edge in snapshot['spans']}
    gold_relevant = set()
    latency_dead = set()
    for audit in audits:
        if audit['tier'] != 'gold':
            continue
        gold_relevant.update(audit['bottleneck_spans'])
        dead = audit['latency_ineligible_route']
        if dead:
            latency_dead.update(dead['path'])

    solo_max_by_span = Counter()
    for row in solo:
        solo_max_by_span[row['span']] = max(solo_max_by_span[row['span']], row['benefit_minutes'])

    frontier_picks = {}
    for option in frontier:
        for span_id, tier_id in option['selection'].items():
            frontier_picks.setdefault(span_id, set()).add(tier_id)

    watches = []
    for candidate in proposal['candidates']:
        span_id = candidate['span']
        base_cap = spans[span_id]['capacity']
        levels = [{'id': None, 'capacity': base_cap, 'cost': 0, 'label': '不升级（现容量）'}]
        levels.extend(sorted(candidate['tiers'], key=lambda tier: (tier['capacity'], tier['cost'], tier['id'])))
        previous_unit = None
        for index in range(1, len(levels)):
            lower, upper = levels[index - 1], levels[index]
            delta_cap = upper['capacity'] - lower['capacity']
            delta_cost = upper['cost'] - lower['cost']
            if delta_cap <= 0:
                continue
            unit = _marginal_unit(lower, upper)
            ratio = (unit / previous_unit) if previous_unit and previous_unit > 0 else None
            previous_unit = unit
            is_cliff = ratio is not None and ratio >= JUMP_RATIO
            is_inversion = delta_cost < 0
            if not (is_cliff or is_inversion):
                continue

            structural = span_id in gold_relevant
            latency_blocked = span_id in latency_dead
            crossed = bool(upper['id'] and upper['id'] in frontier_picks.get(span_id, set()))
            solo_zero = solo_max_by_span.get(span_id, 0) == 0
            in_frontier_family = bool(frontier_picks.get(span_id))
            joint_required = structural and solo_zero and in_frontier_family

            recommend = bool(is_cliff and structural and not latency_blocked)
            reasons = []
            if is_cliff:
                reasons.append(
                    f'每新增 1 Mbps 的边际费用由 {_unit_before(levels, index):.1f} 升至 {unit:.1f}'
                    f'（跳变 ×{ratio:.2f}）'
                )
            if is_inversion:
                reasons.append('更高容量档费用反而更低，存在价格倒挂，应先核实档位口径')
            if latency_blocked:
                reasons.append('该线属于金级时延不合格的更宽路线，增容不能解除时延约束')
            elif not structural:
                reasons.append('该线不在金级时延可行且容量不足的路径上，价位跳变不改变金级最优解')
            if joint_required:
                reasons.append('单线独立增容收益为 0，却出现在同效前沿方案中——属联合提案必需件')
            if crossed:
                reasons.append('当前权衡前沿恰好跨过该跳变的高档位，补充中间价位可能改善费用/改道权衡')

            mid_cap = max(lower['capacity'] + 1, (lower['capacity'] + upper['capacity']) // 2)
            hint_cost = lower['cost'] + (upper['cost'] - lower['cost']) * (mid_cap - lower['capacity']) / delta_cap
            watches.append({
                'span': span_id,
                'span_label': candidate.get('label', span_id),
                'from_tier': {'id': lower['id'], 'capacity': lower['capacity'], 'cost': lower['cost'],
                              'label': lower.get('label')},
                'to_tier': {'id': upper['id'], 'capacity': upper['capacity'], 'cost': upper['cost'],
                            'label': upper.get('label')},
                'capacity_delta': delta_cap,
                'cost_delta': delta_cost,
                'marginal_unit': round(unit, 2),
                'previous_marginal_unit': round(_unit_before(levels, index), 2) if _unit_before(levels, index) is not None else None,
                'jump_ratio': round(ratio, 2) if ratio is not None else None,
                'budget_share': round(delta_cost / proposal['budget'], 4) if proposal['budget'] else None,
                'flag': 'price_inversion' if is_inversion else 'unit_price_cliff',
                'objective_relevant': structural and not latency_blocked,
                'latency_blocked_route': latency_blocked,
                'solo_max_benefit_minutes': solo_max_by_span.get(span_id, 0),
                'joint_required': joint_required,
                'crossed_by_frontier': crossed,
                'recommend_expand_search': recommend,
                'reasons': reasons,
                'suggested_tier': {'capacity': mid_cap, 'cost_hint': round(hint_cost)},
            })
    watches.sort(key=lambda item: (not item['recommend_expand_search'],
                                    -(item['jump_ratio'] or 0), item['span']))
    return watches


def _unit_before(levels, index):
    """当前步是 levels[index-1]→levels[index]；返回上一步的边际单价。"""
    if index < 2:
        return None
    return _marginal_unit(levels[index - 2], levels[index - 1])


def _pareto_frontier(options):
    """在金级同为最优的方案中，按（费用升、改道升）扫描出二维 Pareto 前沿。"""
    ordered = sorted(options, key=lambda item: (item['cost'], item['reroute_minutes'], item['key']))
    frontier = []
    best_reroute = math.inf
    for option in ordered:
        if option['reroute_minutes'] < best_reroute:
            frontier.append(option)
            best_reroute = option['reroute_minutes']
    return frontier


def _basis(snapshot, plan, rows):
    return {
        'window': plan['window'],
        'demand_order': [demand['id'] for demand in snapshot['demands']],
        'demand_tiers': {demand['id']: demand['tier'] for demand in snapshot['demands']},
        'maintenance_orders': [
            {'id': order['id'], 'name': order.get('name', order['id']), 'span': order['span'],
             'cap': order['cap'], 'start': order['start'], 'end': order['end']}
            for order in plan['orders']
        ],
        'slice_count': len(rows),
        'rules': '高等级先分配，同等级按需求 ID 排序；路径按总时延、跳数、线路 ID 序列排序；'
                 '检修限额在半开区间内叠加并取最小值；每段独立使用当段容量。',
    }


def analyze(snapshot, plan, proposal):
    # 搜索期间复用同一拓扑与时间边界；线路字典是副本，改写容量不会污染调用方输入。
    search_topology = Topology({'spans': [dict(edge) for edge in snapshot['spans']]})
    search_boundaries = list(slices(plan['window'], snapshot['demands'], plan['orders']))
    reference_rows = _replay(snapshot, plan, search_topology, search_boundaries)
    reference_index = _ticket_index(reference_rows)
    base_metrics = _aggregate(reference_rows, None)
    baseline = {
        'key': 'baseline', 'selection': {}, 'cost': 0,
        'gold_blocked_minutes': base_metrics['gold_blocked_minutes'],
        'blocked_by_tier': base_metrics['blocked_by_tier'],
        'reroute_minutes': 0, 'restored_minutes': 0, 'gold_restored_minutes': 0,
        'new_blocked_minutes': 0, 'rerouted_demands': [],
    }

    menus = _combo_menu(proposal)
    combos_total = math.prod(len(menu) for menu in menus)
    options = []
    budget_feasible = 0
    truncated = False
    for combo in _iter_combos(menus, proposal['budget']):
        budget_feasible += 1
        selection, cost = {}, 0
        for candidate, choice in zip(proposal['candidates'], combo, strict=True):
            span_id = candidate['span']
            edge = search_topology.spans[span_id]
            if choice is None:
                edge['capacity'] = candidate['base_capacity']
            else:
                selection[span_id] = choice['id']
                edge['capacity'] = choice['capacity']
                cost += choice['cost']
        rows = _replay(snapshot, plan, search_topology, search_boundaries)
        metrics = _aggregate(rows, reference_index)
        options.append({
            'key': '+'.join(f"{span}={tier}" for span, tier in sorted(selection.items())) or 'baseline',
            'selection': selection,
            'cost': cost,
            **metrics,
        })
        if len(options) >= MAX_EVALUATED:
            truncated = True
            break

    if options:
        best_gold = min(option['gold_blocked_minutes'] for option in options)
    else:
        best_gold = baseline['gold_blocked_minutes']
    effective = [option for option in options if option['gold_blocked_minutes'] == best_gold]
    frontier = _pareto_frontier(effective) if effective else []
    frontier_keys = {option['key'] for option in frontier}
    for option in options:
        option['tradeoff_frontier'] = option['key'] in frontier_keys
    recommended = frontier[0] if frontier else baseline
    top_options = sorted(options,
                         key=lambda item: (item['gold_blocked_minutes'], item['cost'],
                                           item['reroute_minutes'], item['key']))[:30]

    audits = route_audit(snapshot)
    solo = _solo_effects(snapshot, plan, proposal, baseline['gold_blocked_minutes'])
    watches = _price_watch(proposal, snapshot, audits, solo, frontier)

    return {
        'input_digest': fingerprint({'snapshot': snapshot, 'plan': plan, 'expansion': proposal}),
        'proposal_name': proposal['name'],
        'budget': proposal['budget'],
        'cost_unit': proposal['cost_unit'],
        'basis': _basis(snapshot, plan, reference_rows),
        'counts': {
            'candidates': len(proposal['candidates']),
            'menus': [len(menu) for menu in menus],
            'combos_total': combos_total,
            'budget_feasible_seen': budget_feasible,
            'evaluated': len(options),
            'evaluation_cap': MAX_EVALUATED,
            'truncated': truncated,
        },
        'baseline': baseline,
        'best_gold_minutes': best_gold,
        'gold_improvement_minutes': baseline['gold_blocked_minutes'] - best_gold,
        'recommended': recommended,
        'tradeoff_frontier': frontier,
        'top_options': top_options,
        'solo_effects': solo,
        'route_audit': audits,
        'price_jumps': watches,
        'search_expansion_required': any(item['recommend_expand_search'] for item in watches),
    }


def _ticket_view(ticket):
    return {
        'id': ticket['id'], 'status': ticket['status'], 'reason': ticket.get('reason'),
        'delay': ticket.get('delay'), 'path': list(ticket.get('path', [])),
        'candidate': list(ticket.get('candidate', [])), 'limiters': list(ticket.get('limiters', [])),
        'tier': ticket['tier'], 'rate': ticket['rate'],
    }


def verify_selection(snapshot, plan, proposal, selection, reported=None):
    """值班员复核：对指定选择独立重放，返回逐段金级证据与上报值比对。"""
    levels, resolved = selection_levels(proposal, selection)
    tier_by_id = {tier['id']: tier for candidate in proposal['candidates'] for tier in candidate['tiers']}
    cost = sum(tier_by_id[tier_id]['cost'] for tier_id in resolved.values())

    reference_rows = _rehearsal_rows(snapshot, plan)
    selected_rows = _rehearsal_rows(_upgraded_snapshot(snapshot, levels), plan)
    reference_index = _ticket_index(reference_rows)
    metrics = _aggregate(selected_rows, reference_index)
    base_metrics = _aggregate(reference_rows, None)

    slices = []
    for before_row, after_row in zip(reference_rows, selected_rows, strict=True):
        before_tickets = {ticket['id']: ticket for ticket in before_row['tickets']}
        after_tickets = {ticket['id']: ticket for ticket in after_row['tickets']}
        gold = []
        for demand in snapshot['demands']:
            if demand['tier'] != 'gold':
                continue
            gold.append({
                'demand': demand['id'], 'name': demand.get('name', demand['id']),
                'duration': after_row['end'] - after_row['start'],
                'before': _ticket_view(before_tickets[demand['id']]),
                'after': _ticket_view(after_tickets[demand['id']]),
            })
        slices.append({'start': after_row['start'], 'end': after_row['end'], 'gold': gold})

    reported_check = None
    if isinstance(reported, dict):
        actual = {'cost': cost,
                  'gold_blocked_minutes': metrics['gold_blocked_minutes'],
                  'reroute_minutes': metrics['reroute_minutes']}
        checks = []
        for field, value in reported.items():
            if field not in actual:
                continue
            checks.append({'field': field, 'reported': value, 'recomputed': actual[field],
                           'match': value == actual[field]})
        reported_check = {'checks': checks, 'matches': all(item['match'] for item in checks) if checks else True}

    return {
        'verified': True,
        'input_digest': fingerprint({'snapshot': snapshot, 'plan': plan, 'expansion': proposal}),
        'selection': resolved,
        'cost': cost,
        'metrics': metrics,
        'baseline_gold_blocked_minutes': base_metrics['gold_blocked_minutes'],
        'gold_improvement_minutes': base_metrics['gold_blocked_minutes'] - metrics['gold_blocked_minutes'],
        'slices': slices,
        'reported_check': reported_check,
        'basis': _basis(snapshot, plan, selected_rows),
    }
