"""端到端探针笔记的离线区间校准与承载影响核算。

方法（标准库、确定性、可复算）：

1. 每条线路的真实时延视为落在先验区间内的变量；每条观测给出端到端和的
   误差区间，其候选路径构成“多择一”约束。
2. 维护 cap=0 的时段视为线路停用：含停用线路的候选路径直接标记排除，
   永不参与解释；cap>0 只是限流，仍可承载探针。
3. 先做单观测筛查（路径先验和区间与观测区间是否相交），无解的观测
   标记为互相矛盾并从联合校准中隔离。
4. 对剩余观测做带析取的区间约束传播（每个候选分支做和约束投影，
   分支取并集的外包壳），迭代到不动点，得到每条线路的可靠外包范围。
   该范围是声音（sound）的：任何与全部笔记相容的赋值都不会落在范围外。
5. 小规模笔记额外枚举路径选择场景，用合取区间传播核对哪些解释在
   联合约束下仍然成立，用于“两套可行解释”的标注。
6. 把校准上界折算为整数时延画像，复用既有逐分钟重放引擎，比较
   保守区间与优先补测后的现行承载差异。
"""
import copy
import math
from itertools import product

from .. import RULESET
from .simulation import simulate
from .topology import Topology

EPS = 1e-7
IDENTIFY_WIDTH = 1.0
MAX_SCENARIOS = 256
MAX_ROUTES_PER_DEMAND = 64
MAX_OPTION_PATHS = 24


def r3(value):
    return round(float(value), 3)


def observation_interval(obs):
    if obs.get('interval') is not None:
        return float(obs['interval'][0]), float(obs['interval'][1])
    return float(obs['measured']) - float(obs['error']), float(obs['measured']) + float(obs['error'])


def _sum_bounds(path_spans, domains):
    return sum(domains[e][0] for e in path_spans), sum(domains[e][1] for e in path_spans)


def admissibility(notebook, obs, path):
    """返回 (是否可用, 阻断原因列表)。维护 cap=0 在观测时刻生效即排除。"""
    blockers = []
    available = set(notebook['available'])
    at = obs.get('at')
    for span_id in path['spans']:
        if span_id not in available:
            blockers.append({'span': span_id, 'kind': 'unavailable', 'orders': []})
        if at is not None:
            closed_orders = [order['id'] for order in notebook['maintenance']
                             if order['span'] == span_id and order['cap'] == 0
                             and order['start'] <= at < order['end']]
            if closed_orders:
                blockers.append({'span': span_id, 'kind': 'maintenance', 'orders': closed_orders})
    return not blockers, blockers


def _project_sum(lo, hi, spans, domains, edge):
    """把 Σ x_e ∈ [lo,hi] 投影到 edge 变量，返回与当前域相交后的区间或 None。"""
    others = [e for e in spans if e != edge]
    base_lo = sum(domains[e][0] for e in others)
    base_hi = sum(domains[e][1] for e in others)
    projected_lo = max(domains[edge][0], lo - base_hi)
    projected_hi = min(domains[edge][1], hi - base_lo)
    if projected_lo > projected_hi + EPS:
        return None
    return [projected_lo, projected_hi]


def _propagate_disjunctive(notebook, observations, viable_map, initial_domains):
    """带析取候选的区间传播，返回声音外包域与迭代次数。"""
    domains = {e: [float(v[0]), float(v[1])] for e, v in initial_domains.items()}
    for iterations in range(200):
        changed = False
        for obs in observations:
            candidates = viable_map[obs['id']]
            if not candidates:
                continue
            low, high = observation_interval(obs)
            path_by_id = {p['id']: p for p in notebook['paths']}
            for edge in domains:
                branch_intervals = []
                for path_id in candidates:
                    spans = path_by_id[path_id]['spans']
                    if edge in spans:
                        projected = _project_sum(low, high, spans, domains, edge)
                        if projected is not None:
                            branch_intervals.append(projected)
                    else:
                        # 选择这条不含该边的路径时，本观测对该边没有约束
                        branch_intervals.append([domains[edge][0], domains[edge][1]])
                if not branch_intervals:
                    continue
                next_lo = max(domains[edge][0], min(item[0] for item in branch_intervals))
                next_hi = min(domains[edge][1], max(item[1] for item in branch_intervals))
                if next_lo > next_hi + EPS:
                    # 析取分支在当前外包域下全部失效；保留旧域并交由场景枚举诊断
                    continue
                if abs(next_lo - domains[edge][0]) > 1e-9 or abs(next_hi - domains[edge][1]) > 1e-9:
                    domains[edge] = [next_lo, next_hi]
                    changed = True
        if not changed:
            return domains, iterations + 1, True
    return domains, 200, False


def _conjunctive_box(notebook, choices, initial_domains):
    """单个路径选择场景的合取区间传播；盒子非空且约束相容时返回域。"""
    domains = {e: [float(v[0]), float(v[1])] for e, v in initial_domains.items()}
    path_by_id = {p['id']: p for p in notebook['paths']}
    obs_by_id = {o['id']: o for o in notebook['observations']}
    constraints = []
    for obs_id, path_id in choices.items():
        obs = obs_by_id[obs_id]
        low, high = observation_interval(obs)
        constraints.append((low, high, path_by_id[path_id]['spans']))
    for _ in range(200):
        changed = False
        for low, high, spans in constraints:
            for edge in spans:
                projected = _project_sum(low, high, spans, domains, edge)
                if projected is None:
                    return None
                if abs(projected[0] - domains[edge][0]) > 1e-10 or abs(projected[1] - domains[edge][1]) > 1e-10:
                    domains[edge] = projected
                    changed = True
        if not changed:
            break
    for low, high, spans in constraints:
        sum_lo, sum_hi = _sum_bounds(spans, domains)
        if sum_lo > high + EPS or sum_hi < low - EPS:
            return None
    return domains


def _enumerate_joint(notebook, consistent, viable_map, domains):
    """枚举路径选择场景，返回每个观测在可行场景中出现过的解释。"""
    product_size = 1
    for obs in consistent:
        product_size *= max(1, len(viable_map[obs['id']]))
    if product_size > MAX_SCENARIOS:
        return {'enumerated': False, 'total': product_size, 'feasible': None, 'explanations': {}}
    axes = [[(obs['id'], pid) for pid in viable_map[obs['id']]] for obs in consistent]
    total = 0
    feasible_count = 0
    explanations = {obs['id']: set() for obs in consistent}
    for combo in product(*axes):
        total += 1
        choices = dict(combo)
        if _conjunctive_box(notebook, choices, domains) is not None:
            feasible_count += 1
            for obs_id, path_id in combo:
                explanations[obs_id].add(path_id)
    return {'enumerated': True, 'total': total, 'feasible': feasible_count,
            'explanations': {obs_id: sorted(ids) for obs_id, ids in explanations.items()}}


def _append_supplement(notebook, refine):
    observations = list(notebook['observations'])
    base_id = f"sup-{refine['path']}"
    ident = base_id
    suffix = 1
    existing = {obs['id'] for obs in observations}
    while ident in existing:
        suffix += 1
        ident = f'{base_id}-{suffix}'
    measured, error = float(refine['measured']), float(refine['error'])
    observations.append({'id': ident, 'group': '优先补测', 'at': refine.get('at'),
                          'measured': measured, 'error': error,
                          'interval': [measured - error, measured + error],
                          'paths': [refine['path']], 'note': '值班员安排的优先补测试算观测',
                          'supplement': True})
    working = dict(notebook)
    working['observations'] = observations
    return working, ident


def solve_calibration(notebook, refine=None):
    """返回 (JSON 友好的校准报告, 全精度域字典)。"""
    working, supplement_id = (notebook, None) if refine is None else _append_supplement(notebook, refine)
    path_by_id = {path['id']: path for path in working['paths']}
    prior_domains = {span['id']: [float(span['range'][0]), float(span['range'][1])]
                     for span in working['spans']}

    screened = []
    viable_map = {}
    for obs in working['observations']:
        low, high = observation_interval(obs)
        candidates = []
        viable = []
        for path_id in obs['paths']:
            path = path_by_id[path_id]
            allowed, blockers = admissibility(working, obs, path)
            prior_lo, prior_hi = _sum_bounds(path['spans'], prior_domains)
            if not allowed:
                state = 'excluded_maintenance' if any(b['kind'] == 'maintenance' for b in blockers) \
                    else 'excluded_available'
            elif prior_lo <= high + EPS and prior_hi >= low - EPS:
                state = 'feasible'
                viable.append(path_id)
            else:
                state = 'infeasible_interval'
            candidates.append({'path': path_id, 'name': path['name'], 'spans': list(path['spans']),
                               'state': state, 'blockers': blockers,
                               'prior_sum': [r3(prior_lo), r3(prior_hi)]})
        viable_map[obs['id']] = viable
        screened.append({'obs': obs, 'candidates': candidates})

    consistent = [item['obs'] for item in screened if viable_map[item['obs']['id']]]
    domains, passes, converged = _propagate_disjunctive(working, consistent, viable_map, prior_domains)
    joint = _enumerate_joint(working, consistent, viable_map, domains)

    range_rows = []
    for span in working['spans']:
        sid = span['id']
        lo, hi = domains[sid]
        prior_lo, prior_hi = prior_domains[sid]
        width = hi - lo
        prior_width = prior_hi - prior_lo
        observed_by = sorted({obs['id'] for obs in working['observations']
                              for pid in obs['paths']
                              if sid in path_by_id[pid]['spans']
                              and pid in viable_map[obs['id']]})
        if width <= IDENTIFY_WIDTH + EPS:
            status = 'identified'
        elif width < prior_width - 1e-6:
            status = 'tightened'
        else:
            status = 'unresolved'
        range_rows.append({'span': sid, 'name': span['name'], 'nominal': span['delay'],
                           'prior': [r3(prior_lo), r3(prior_hi)], 'range': [r3(lo), r3(hi)],
                           'width': r3(width), 'prior_width': r3(prior_width),
                           'reduction': r3(0 if prior_width <= 0 else max(0.0, 1 - width / prior_width)),
                           'status': status, 'observed_by': observed_by})

    observation_rows = []
    contradictions = []
    maintenance_exclusions = []
    ambiguous_ids = []
    for item in screened:
        obs = item['obs']
        low, high = observation_interval(obs)
        candidate_rows = []
        for candidate in item['candidates']:
            pid = candidate['path']
            row = dict(candidate)
            cal_lo, cal_hi = _sum_bounds(candidate['spans'], domains)
            row['calibrated_sum'] = [r3(cal_lo), r3(cal_hi)]
            overlap = cal_lo <= high + EPS and cal_hi >= low - EPS
            if candidate['state'] == 'feasible':
                if joint['enumerated'] and obs['id'] in joint['explanations']:
                    row['globally_viable'] = pid in joint['explanations'][obs['id']]
                    row['feasible'] = row['globally_viable']
                else:
                    row['globally_viable'] = None
                    row['feasible'] = overlap
            else:
                row['globally_viable'] = False
                row['feasible'] = False
            candidate_rows.append(row)
            if candidate['state'].startswith('excluded'):
                for blocker in candidate['blockers']:
                    maintenance_exclusions.append({
                        'observation': obs['id'], 'group': obs['group'], 'at': obs.get('at'),
                        'path': pid, 'path_name': candidate['name'],
                        'span': blocker['span'], 'kind': blocker['kind'], 'orders': blocker['orders']})
        feasible_paths = [row['path'] for row in candidate_rows if row['feasible']]
        if not viable_map[obs['id']]:
            admissible_states = [c['state'] for c in item['candidates']
                                  if not c['state'].startswith('excluded')]
            kind = 'interval_inconsistent' if admissible_states else 'no_available_path'
            status = 'contradictory'
            if kind == 'interval_inconsistent':
                message = (f"观测区间 [{r3(low)}, {r3(high)}] 与全部候选路径的先验/校准区间不相容，"
                           '没有可行解释；疑似误差记录、单位或时钟问题，应复核后再纳入校准')
            else:
                blocked = '、'.join(f"{b['span']}({'/'.join(b['orders']) or '当天不可用'})"
                                  for c in item['candidates'] for b in c['blockers'])
                message = f"全部候选路径都被当天可用性或维护排除（{blocked}），不能用于解释该观测"
            contradictions.append({'observation': obs['id'], 'group': obs['group'], 'at': obs.get('at'),
                                   'interval': [r3(low), r3(high)], 'kind': kind, 'message': message,
                                   'candidates': [c['path'] for c in item['candidates']]})
        elif len(feasible_paths) >= 2:
            status = 'ambiguous'
            ambiguous_ids.append(obs['id'])
            message = f"存在 {len(feasible_paths)} 套区间可行解释：{'、'.join(feasible_paths)}"
        else:
            status = 'explained'
            message = f"唯一区间可行解释：{feasible_paths[0] if feasible_paths else '（传播后无）'}"
        observation_rows.append({'id': obs['id'], 'group': obs['group'], 'at': obs.get('at'),
                                 'measured': r3(obs['measured']), 'error': r3(obs['error']),
                                 'interval': [r3(low), r3(high)], 'note': obs.get('note', ''),
                                 'supplement': bool(obs.get('supplement')),
                                 'status': status, 'message': message,
                                 'feasible_paths': feasible_paths, 'candidates': candidate_rows})

    report = {
        'ruleset': RULESET + '/probe-interval-v1',
        'notebook_name': working['name'],
        'day': working['day'],
        'units': working['units'],
        'supplement_id': supplement_id,
        'ranges': range_rows,
        'paths': [{'id': p['id'], 'name': p['name'], 'spans': list(p['spans']),
                   'sum_range': [r3(_sum_bounds(p['spans'], domains)[0]),
                                 r3(_sum_bounds(p['spans'], domains)[1])]}
                  for p in working['paths']],
        'observations': observation_rows,
        'contradictions': contradictions,
        'maintenance_exclusions': maintenance_exclusions,
        'joint_scenarios': {k: v for k, v in joint.items() if k != 'explanations'} |
                           {'explanations': joint['explanations']},
        'propagation': {'passes': passes, 'converged': converged},
        'summary': {
            'observations': len(observation_rows),
            'consistent': len(consistent),
            'contradictory': len(contradictions),
            'ambiguous': ambiguous_ids,
            'explained': sum(1 for row in observation_rows if row['status'] == 'explained'),
            'identified_spans': [r['span'] for r in range_rows if r['status'] == 'identified'],
            'tightened_spans': [r['span'] for r in range_rows if r['status'] == 'tightened'],
            'unresolved_spans': [r['span'] for r in range_rows if r['status'] == 'unresolved'],
            'maintenance_barred_candidates': len(maintenance_exclusions),
        },
    }
    return report, domains


def calibrate_notes(notebook, refine=None):
    report, _ = solve_calibration(notebook, refine)
    return report


def delay_profile_snapshot(snapshot, domains):
    """用校准区间上界（向上取整到整数毫秒）构造时延画像拓扑。"""
    profiled = copy.deepcopy(snapshot)
    for edge in profiled['spans']:
        if edge['id'] in domains:
            upper = domains[edge['id']][1]
            edge['delay'] = max(1, math.ceil(upper - 1e-7))
    return profiled


def _compact_result(result):
    demand_minutes = {}
    route_minutes = {}
    for row in result['slices']:
        duration = row['end'] - row['start']
        for ticket in row['rehearsal']['tickets']:
            bucket = demand_minutes.setdefault(ticket['id'], {'routed': 0, 'blocked': 0})
            bucket[ticket['status']] = bucket.get(ticket['status'], 0) + duration
            if ticket['status'] == 'routed' and ticket['path']:
                routes = route_minutes.setdefault(ticket['id'], {})
                key = ' → '.join(ticket['path'])
                routes[key] = routes.get(key, 0) + duration
    return {'summary': result['summary'],
            'demand_minutes': demand_minutes,
            'routes': {demand: [{'path': key.split(' → '), 'minutes': minutes}
                                for key, minutes in sorted(routes.items(), key=lambda item: (-item[1], item[0]))]
                       for demand, routes in route_minutes.items()}}


def compute_carrying(snapshot, plan, base_domains, refined_domains=None):
    nominal = _compact_result(simulate(snapshot, plan))
    conservative = _compact_result(simulate(delay_profile_snapshot(snapshot, base_domains), plan))
    carrying = {'nominal': nominal, 'conservative': conservative}
    nom_blocked = nominal['summary']['minutes'].get('blocked', 0)
    cons_blocked = conservative['summary']['minutes'].get('blocked', 0)
    carrying['delta_conservative'] = {
        'blocked_minutes': cons_blocked - nom_blocked,
        'routed_minutes': conservative['summary']['minutes'].get('routed', 0)
        - nominal['summary']['minutes'].get('routed', 0)}
    if refined_domains is not None:
        refined = _compact_result(simulate(delay_profile_snapshot(snapshot, refined_domains), plan))
        carrying['refined'] = refined
        ref_blocked = refined['summary']['minutes'].get('blocked', 0)
        carrying['delta_refined_vs_conservative'] = {
            'blocked_minutes': ref_blocked - cons_blocked,
            'routed_minutes': refined['summary']['minutes'].get('routed', 0)
            - conservative['summary']['minutes'].get('routed', 0)}
    return carrying


def enumerate_demand_routes(snapshot, source, target, limit=MAX_ROUTES_PER_DEMAND):
    adjacency = Topology(snapshot).adjacency
    found = []

    def walk(site, used_edges, path):
        if len(found) >= limit:
            return
        if site == target:
            found.append(list(path))
            return
        for edge in adjacency.get(site, ()):
            if edge['id'] in used_edges:
                continue
            used_edges.add(edge['id'])
            path.append(edge['id'])
            walk(edge['target'], used_edges, path)
            path.pop()
            used_edges.remove(edge['id'])

    walk(source, set(), [])
    return found


def build_cap_checks(snapshot, domains, nominal_compact):
    span_by_id = {edge['id']: edge for edge in snapshot['spans']}
    bearing = nominal_compact.get('routes', {})
    checks = []
    for demand in snapshot['demands']:
        routes = enumerate_demand_routes(snapshot, demand['source'], demand['target'])
        route_rows = []
        for path in routes:
            low = high = nominal_sum = 0.0
            for sid in path:
                edge = span_by_id[sid]
                nominal_sum += edge['delay']
                if sid in domains:
                    low += domains[sid][0]
                    high += domains[sid][1]
                else:
                    low += edge['delay']
                    high += edge['delay']
            if high <= demand['limit'] + EPS:
                verdict = 'within_cap'
            elif low > demand['limit'] + EPS:
                verdict = 'over_cap'
            else:
                verdict = 'straddles_cap'
            route_rows.append({'path': path, 'interval': [r3(low), r3(high)],
                                'nominal_delay': nominal_sum, 'verdict': verdict})
        if any(row['verdict'] == 'within_cap' for row in route_rows):
            conclusion = 'supported'
        elif routes and all(row['verdict'] == 'over_cap' for row in route_rows):
            conclusion = 'unsupported'
        else:
            conclusion = 'indeterminate'
        conservative_route = min(route_rows, key=lambda row: (row['interval'][1], row['nominal_delay'])) \
            if route_rows else None
        current = sorted(bearing.get(demand['id'], []), key=lambda row: -row['minutes'])
        current_path = current[0]['path'] if current else None
        checks.append({'demand': demand['id'], 'name': demand['name'],
                       'source': demand['source'], 'target': demand['target'],
                       'tier': demand['tier'], 'rate': demand['rate'], 'limit': demand['limit'],
                       'conclusion': conclusion,
                       'current_path': current_path,
                       'current_routed_minutes': current[0]['minutes'] if current else 0,
                       'current_blocked_minutes': nominal_compact['demand_minutes']
                       .get(demand['id'], {}).get('blocked', 0),
                       'conservative_route': conservative_route, 'routes': route_rows})
    return checks


def build_refinement_options(notebook, snapshot, plan, base_domains, conservative_blocked):
    """对每条候选路径做一次“窄带补测”的 What-if，量化对阻断分钟的影响。"""
    options = []
    for path in notebook['paths'][:MAX_OPTION_PATHS]:
        pid = path['id']
        base_lo, base_hi = _sum_bounds(path['spans'], base_domains)
        width = max(0.0, base_hi - base_lo)
        measured = (base_lo + base_hi) / 2
        error = round(min(0.5, max(0.2, width * 0.05)), 2)
        refine = {'path': pid, 'measured': round(measured, 3), 'error': error, 'at': None}
        report, refined_domains = solve_calibration(notebook, refine)
        compact = _compact_result(simulate(delay_profile_snapshot(snapshot, refined_domains), plan))
        blocked = compact['summary']['minutes'].get('blocked', 0)
        gained = []
        for sid in path['spans']:
            before = base_domains[sid][1] - base_domains[sid][0]
            after = refined_domains[sid][1] - refined_domains[sid][0]
            if before - after > 1e-6:
                gained.append({'span': sid, 'before_width': r3(before), 'after_width': r3(after)})
        serves = sorted({obs['id'] for obs in notebook['observations'] if pid in obs['paths']})
        options.append({'path': pid, 'name': path['name'], 'spans': list(path['spans']),
                        'current_sum': [r3(base_lo), r3(base_hi)],
                        'suggested': {'measured': refine['measured'], 'error': error,
                                      'interval': [r3(refine['measured'] - error), r3(refine['measured'] + error)]},
                        'blocked_minutes': blocked,
                        'routed_minutes': compact['summary']['minutes'].get('routed', 0),
                        'recovered_blocked_minutes': conservative_blocked - blocked,
                        'width_gains': gained, 'serves_observations': serves,
                        'priority_score': (conservative_blocked - blocked) * 100
                        + sum(item['before_width'] - item['after_width'] for item in gained)})
    options.sort(key=lambda item: (-item['priority_score'], item['path']))
    return options


def analyze_probes(notebook, snapshot=None, plan=None, refine=None):
    """校准 +（可选）业务上限核对与现行承载对照，返回完整交付报告。"""
    base_report, base_domains = solve_calibration(notebook)
    refined_report = refined_domains = None
    if refine is not None:
        refined_report, refined_domains = solve_calibration(notebook, refine)
    report = {'ruleset': base_report['ruleset'],
              'calibration': refined_report or base_report,
              'base_calibration': base_report,
              'refine': refine}
    if snapshot is not None and plan is not None:
        carrying = compute_carrying(snapshot, plan, base_domains, refined_domains)
        report['carrying'] = carrying
        report['cap_checks'] = build_cap_checks(snapshot, base_domains, carrying['nominal'])
        if refined_domains is not None:
            report['refined_cap_checks'] = build_cap_checks(snapshot, refined_domains, carrying['nominal'])
        report['refinement_options'] = build_refinement_options(
            notebook, snapshot, plan, base_domains,
            carrying['conservative']['summary']['minutes'].get('blocked', 0))
    return report
