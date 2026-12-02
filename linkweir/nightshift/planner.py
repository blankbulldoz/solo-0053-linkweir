"""夜班后台传输编排核心：可行窗口、精确 DP 选排、方案校验与核算。

模型
----
* 时间以整数分钟为原子，半开区间 ``[start, end)``；
* 一个“连接段”（run）是同一路由、同一速率档下的连续传输，每段对应一次
  连接打开；段数即连接打开次数，``run_count - 1`` 为重开次数；
* 相邻两段之间的空档为暂停，长度不得超过 ``max_pause_minutes``；
* 每段必须落在该 (路由, 速率档) 的逐分钟可行窗口内（在线业务与检修后的
  剩余有向容量足够），且路由端到端时延不超过预算；
* 总量以 ``Mbps·分钟`` 为记账单位（1 Mbps·分钟 = 60 Mbit = 7.5 MB），
  与既有 Mbps/分钟规约保持整数核算。

优化器在“容量事件网格”上做段序列动态规划：网格边界取规划窗与在线
重放的全部需求/检修起止分钟（余量在相邻边界间恒定）。状态 ``(i, v)``
表示上一段在网格边界 ``B[i]`` 结束、已交付 ``v`` 个单位；转移选择下一段
的起始网格 ``s ≥ i``（``B[i]`` 到 ``B[s]`` 为暂停，非首段受暂停上限
约束）、一个时延合格的 (路由, 速率档) 以及结束网格 ``j``——运行可在任意
网格边界切换到更高档或备用路线，而不必用尽当前组合的最大窗口。若本段
即可补足总量，最后一段按剩余量截断到整分钟。由此分别求“最早完成”与
“最少连接段”的最优排法；产出后再由独立校验器按逐分钟余量、时延、
暂停、时限与总量复核。
"""
from collections import defaultdict

from .. import RULESET
from .residual import aggregate_idle, audit_routes, minute_residual, online_replay

NIGHT_RULESET = 'linkweir/nightshift-plan-v1'

EARLY = 'earliest_finish'
RECONNECT = 'fewest_reconnects'


# ---------------------------------------------------------------------------
# 方案构造与校验
# ---------------------------------------------------------------------------

def make_run(route, tier, start, end, seq, window_end=None):
    duration = end - start
    units = tier * duration
    mbit = units * 60
    mb = mbit / 8
    return {
        'seq': seq,
        'start': start,
        'end': end,
        'route_id': route['id'],
        'role': route['role'],
        'path': list(route['path']),
        'tier': tier,
        'delay_ms': route['delay_ms'],
        'duration_min': duration,
        'units': units,
        'mbit': mbit,
        'mb': int(mb) if mbit % 8 == 0 else round(mb, 3),
        'feasible_window_end': window_end if window_end is not None else end,
    }


def plan_metrics(runs, transfer):
    runs = sorted(runs, key=lambda run: (run['start'], run['end'], run['seq']))
    active_minutes = sum(run['duration_min'] for run in runs)
    delivered_units = sum(run['units'] for run in runs)
    gaps = [runs[i + 1]['start'] - runs[i]['end'] for i in range(len(runs) - 1)]
    tier_minutes = defaultdict(int)
    route_runs = defaultdict(int)
    route_minutes = defaultdict(int)
    for run in runs:
        tier_minutes[str(run['tier'])] += run['duration_min']
        route_runs[run['route_id']] += 1
        route_minutes[run['route_id']] += run['duration_min']
    finish = runs[-1]['end'] if runs else transfer['earliest_start']
    start = runs[0]['start'] if runs else transfer['earliest_start']
    return {
        'start': start,
        'finish': finish,
        'completion_min': finish,
        'span_minutes': finish - start,
        'run_count': len(runs),
        'connection_opens': len(runs),
        'reopen_count': max(0, len(runs) - 1),
        'active_minutes': active_minutes,
        'pause_minutes': sum(max(0, gap) for gap in gaps),
        'max_pause_observed': max(gaps, default=0),
        'gaps': gaps,
        'delivered_units': delivered_units,
        'delivered_mbit': delivered_units * 60,
        'delivered_mb': delivered_units * 7.5,
        'required_units': transfer['required_units'],
        'required_mb': transfer['volume_mb'],
        'spare_units': max(0, delivered_units - transfer['required_units']),
        'tier_minutes': dict(sorted(tier_minutes.items(), key=lambda kv: int(kv[0]))),
        'route_runs': dict(route_runs),
        'route_minutes': dict(route_minutes),
    }


def validate_plan(document, routes_by_id, runs, residual):
    """对任意候选排法做独立复核，返回违规清单（空清单即成立）。

    ``residual`` 为 ``residual.py`` 派生的逐分钟余量矩阵
    ``{span_id: [minute...]}``。
    """
    transfer = document['transfer']
    es, lf = transfer['earliest_start'], transfer['latest_finish']
    violations = []
    ordered = sorted(runs, key=lambda run: (run['start'], run['end']))

    if not ordered:
        return [{'code': 'empty_plan', 'message': '没有任何传输段'}]

    if ordered[0]['start'] < es:
        violations.append({'code': 'before_earliest_start',
                           'message': f"首段早于最早开跑 {es}", 'limit': es,
                           'actual': ordered[0]['start']})
    if ordered[-1]['end'] > lf:
        violations.append({'code': 'deadline_exceeded',
                           'message': f"最后完成 {ordered[-1]['end']} 晚于最后完成时限 {lf}",
                           'limit': lf, 'actual': ordered[-1]['end']})

    for index, run in enumerate(ordered):
        if run['end'] <= run['start']:
            violations.append({'code': 'bad_interval', 'run': run.get('seq'),
                               'message': '传输段区间长度必须为正'})
            continue
        route = routes_by_id.get(run['route_id'])
        if route is None:
            violations.append({'code': 'unknown_route', 'run': run.get('seq'),
                               'route_id': run['route_id'],
                               'message': f"路线 {run['route_id']} 不在核查清单中"})
            continue
        if route['delay_ms'] > transfer['delay_limit_ms']:
            violations.append({
                'code': 'route_latency', 'run': run.get('seq'), 'route_id': route['id'],
                'message': f"路线 {route['id']} 端到端时延 {route['delay_ms']}ms 超过预算 "
                           f"{transfer['delay_limit_ms']}ms",
                'delay_ms': route['delay_ms'], 'limit_ms': transfer['delay_limit_ms'],
                'path': route['path'], 'segments': route['segments'],
                'worst_segment': max(route['segments'], key=lambda seg: seg['delay_ms']),
            })
        limiters = []
        for minute in range(run['start'], run['end']):
            if minute >= lf or minute < es:
                continue
            for span_id in run['path']:
                if residual[span_id][minute] < run['tier']:
                    limiters.append({'minute': minute, 'span': span_id,
                                     'residual_mbps': residual[span_id][minute],
                                     'required_mbps': run['tier']})
        if limiters:
            first = limiters[0]
            spans = sorted({item['span'] for item in limiters})
            violations.append({
                'code': 'capacity', 'run': run.get('seq'), 'route_id': route['id'],
                'message': f"段 {run.get('seq')} 在 {len(limiters)} 个分钟-线路对上余量不足",
                'limiters': limiters[:12], 'limiter_spans': spans,
                'first': first,
            })
        if index > 0:
            gap = run['start'] - ordered[index - 1]['end']
            if gap < 0:
                violations.append({'code': 'overlap', 'run': run.get('seq'),
                                   'message': f"段 {ordered[index - 1].get('seq')} 与段 {run.get('seq')} 时间重叠"})
            elif gap > transfer['max_pause_minutes']:
                violations.append({
                    'code': 'pause_exceeded', 'run': run.get('seq'),
                    'message': f"第 {ordered[index - 1].get('seq')} 段与第 {run.get('seq')} 段之间暂停 "
                               f"{gap} 分钟，超过最长暂停 {transfer['max_pause_minutes']} 分钟",
                    'pause_minutes': gap,
                    'limit_minutes': transfer['max_pause_minutes'],
                    'from_end': ordered[index - 1]['end'], 'to_start': run['start'],
                })

    metrics = plan_metrics(ordered, transfer)
    if metrics['delivered_units'] < transfer['required_units']:
        violations.append({
            'code': 'volume_short',
            'message': f"总量不足：交付 {metrics['delivered_units']} 单位，需要 "
                       f"{transfer['required_units']} 单位",
            'delivered_units': metrics['delivered_units'],
            'required_units': transfer['required_units'],
            'short_units': transfer['required_units'] - metrics['delivered_units'],
        })
    return violations


def merge_adjacent(runs):
    """合并首尾相接且路由/速率相同的段，避免把一次连接误计为多次重开。"""
    merged = []
    for run in sorted(runs, key=lambda item: (item['start'], item['end'])):
        if (merged and merged[-1]['route_id'] == run['route_id']
                and merged[-1]['tier'] == run['tier'] and merged[-1]['end'] == run['start']):
            previous = merged[-1]
            previous['end'] = run['end']
            previous['duration_min'] = previous['end'] - previous['start']
            previous['units'] = previous['tier'] * previous['duration_min']
            previous['mbit'] = previous['units'] * 60
            previous['mb'] = int(previous['mbit'] / 8) if previous['mbit'] % 8 == 0 else round(previous['mbit'] / 8, 3)
            previous['feasible_window_end'] = max(previous.get('feasible_window_end', previous['end']),
                                                 run.get('feasible_window_end', run['end']))
        else:
            merged.append(dict(run))
    for seq, run in enumerate(merged, 1):
        run['seq'] = seq
    return merged


def build_plan(document, routes, runs, plan_id, style, objective, note=None,
               residual_model=None):
    routes_by_id = {route['id']: route for route in routes}
    ordered = merge_adjacent(runs)
    if residual_model is None:
        residual_model = document.get('_residual_model')
    violations = validate_plan(document, routes_by_id, ordered, residual_model['residual'])
    plan = {
        'id': plan_id,
        'style': style,
        'objective': objective,
        'note': note,
        'runs': ordered,
        'metrics': plan_metrics(ordered, document['transfer']),
        'validation': {'ok': not violations, 'violations': violations},
    }
    return plan


# ---------------------------------------------------------------------------
# 精确 DP 求解
# ---------------------------------------------------------------------------

def _grid_boundaries(document, residual_model):
    """把规划窗按在线重放的事件边界压缩成恒定余量网格。

    余量只在需求/检修的起止分钟变化，因此最优排法的非末尾段边界只需落在
    这些网格点上；最后一段按总量在分钟精度截断。
    """
    transfer = document['transfer']
    es, lf = transfer['earliest_start'], transfer['latest_finish']
    points = {es, lf}
    for slice_row in residual_model['slices']:
        for point in (slice_row['start'], slice_row['end']):
            if es < point < lf:
                points.add(point)
    return sorted(points)


def _segment_ok(route, tier, residual, left, right):
    for minute in range(left, right):
        if any(residual[span_id][minute] < tier for span_id in route['path']):
            return False
    return True


def solve_optimal(document, residual_model, routes, objective, allowed_tiers=None):
    """在事件网格上做段序列 DP，返回指定目标的最优可行方案；无解返回 None。

    状态 ``(i, v)``：上一段在网格边界 ``B[i]`` 结束、已交付 ``v`` 单位，
    并记录到达该状态的最少段数与前驱。转移选择下一段的起始网格 ``s ≥ i``
    （``i`` 与 ``s`` 之间为暂停，非首段受暂停上限约束）、(路由, 速率档)
    以及结束网格 ``j``（该组合在 ``[B[s], B[j])`` 全程可行）。若本段即可
    补足总量，则按剩余量截断到整分钟生成完成候选。
    """
    transfer = document['transfer']
    es, lf = transfer['earliest_start'], transfer['latest_finish']
    need = transfer['required_units']
    pause_limit = transfer['max_pause_minutes']
    tiers = set(allowed_tiers or transfer['rate_tiers'])
    residual = residual_model['residual']
    boundaries = _grid_boundaries(document, residual_model)
    usable = [route for route in routes if route['delay_ok']
              and any(tier in tiers for tier in transfer['rate_tiers'])]
    n_segments = len(boundaries) - 1
    # 预计算每个 (路由, 速率档) 在每个网格段上是否全程可行。
    seg_ok = {}
    for route in usable:
        for tier in transfer['rate_tiers']:
            if tier not in tiers:
                continue
            seg_ok[(route['id'], tier)] = [
                _segment_ok(route, tier, residual, boundaries[q], boundaries[q + 1])
                for q in range(n_segments)
            ]

    # dp[(i, v)] = (最少段数, 前驱键, 到达该状态追加的段)
    dp = {(0, 0): (0, None, None)}
    by_index = defaultdict(dict)
    by_index[0][0] = (0, 0)
    finishes = []

    for i in range(len(boundaries)):
        end_time = boundaries[i]
        for v in list(by_index.get(i, {}).keys()):
            key = (i, v)
            k, pred_key, _last = dp[key]
            for route in usable:
                for tier in transfer['rate_tiers']:
                    if tier not in tiers:
                        continue
                    ok_segments = seg_ok[(route['id'], tier)]
                    # 枚举下一段起始网格 s：i..s-1 为暂停/等待。
                    for s in range(i, n_segments):
                        start_time = boundaries[s]
                        gap = start_time - end_time
                        if k > 0 and gap > pause_limit:
                            continue
                        if not ok_segments[s]:
                            continue
                        # 从 s 起连续可行的段数 q：段 [s, q) 均可行，
                        # 运行结束网格索引 j 可取 s+1 .. q（B[j] 为边界）。
                        q = s
                        while q < n_segments and ok_segments[q]:
                            q += 1
                        for j in range(s + 1, q + 1):
                            run_end_time = boundaries[j]
                            duration = run_end_time - start_time
                            weight = tier * duration
                            if v + weight >= need:
                                need_duration = (need - v + tier - 1) // tier
                                if need_duration > duration:
                                    continue
                                finish_time = start_time + need_duration
                                final_run = make_run(route, tier, start_time, finish_time,
                                                     k + 1, window_end=run_end_time)
                                signature = _signature_from_chain(dp, key, final_run)
                                finishes.append({
                                    'completion': finish_time,
                                    'run_count': k + 1,
                                    'source_key': key,
                                    'final_run': final_run,
                                    'signature': signature,
                                    'role_rank': _role_rank(final_run),
                                })
                            else:
                                new_key = (j, v + weight)
                                new_k = k + 1
                                old = dp.get(new_key)
                                if old is None or new_k < old[0]:
                                    run = make_run(route, tier, start_time, run_end_time,
                                                   new_k, window_end=run_end_time)
                                    dp[new_key] = (new_k, key, run)
                                    by_index[j][v + weight] = new_key

    if not finishes:
        return None

    if objective == RECONNECT:
        finishes.sort(key=lambda item: (item['run_count'], item['completion'],
                                        item['role_rank'], item['signature']))
    else:
        finishes.sort(key=lambda item: (item['completion'], item['run_count'],
                                        item['role_rank'], item['signature']))
    best = finishes[0]

    runs = []
    cursor = best['source_key']
    while cursor is not None:
        _k, pred_key, run = dp[cursor]
        if run is not None:
            runs.append(run)
        cursor = pred_key
    runs.reverse()
    runs.append(best['final_run'])

    objective_label = 'fewest_reconnects' if objective == RECONNECT else 'earliest_finish'
    single_low = (allowed_tiers is not None
                  and allowed_tiers == {min(transfer['rate_tiers'])})
    style = 'low_rate_consolidated' if single_low else 'full_rate_first'
    plan = build_plan(document, routes, runs,
                      plan_id=f'opt-{objective_label}', style=style, objective=objective_label,
                      residual_model=residual_model)
    plan['optimizer'] = {
        'objective': objective_label,
        'allowed_tiers': sorted(allowed_tiers) if allowed_tiers is not None else list(transfer['rate_tiers']),
        'grid_boundaries': boundaries,
        'candidate_finishes': len(finishes),
        'dp_states': len(dp),
    }
    return plan


def _role_rank(run):
    return {'primary': 0, 'backup': 1, 'candidate': 2}.get(run['role'], 3)


def _signature_from_chain(dp, pred_key, final_run):
    parts = [(final_run['start'], final_run['end'], final_run['route_id'], final_run['tier'])]
    cursor = pred_key
    while cursor is not None:
        _k, pred, run = dp[cursor]
        if run is not None:
            parts.append((run['start'], run['end'], run['route_id'], run['tier']))
        cursor = pred
    parts.reverse()
    return '|'.join(f'{a}:{b}:{r}:{t}' for a, b, r, t in parts)


# ---------------------------------------------------------------------------
# 刻意构造的“直觉排法”反例（总量视角可行，具体计划被规则否决）
# ---------------------------------------------------------------------------

def naive_primary_gap_plan(document, routes, residual_model):
    """只按主用路线最高档把两个短空档填满：忽略跨维护的暂停上限。"""
    transfer = document['transfer']
    primary = next((route for route in routes
                    if route['role'] == 'primary' and route['source_kind'] == 'declared'), None)
    if primary is None:
        return None
    tier = max(transfer['rate_tiers'])
    windows = primary['tier_windows'].get(str(tier), [])
    runs = [make_run(primary, tier, start, end, index + 1)
            for index, (start, end) in enumerate(windows)]
    plan = build_plan(document, routes, runs, 'naive-primary-gaps',
                      'naive_total_idle_gap_pack', 'aggregate_only',
                      note='只统计主用路线最高档空档总量，未编排跨维护桥接，也未检查段间暂停',
                      residual_model=residual_model)
    plan['expected_failure_kinds'] = ['pause_exceeded', 'volume_short']
    return plan


def naive_delay_detour_plan(document, routes, residual_model):
    """按最大空闲总量选路，选中高容量但端到端时延超预算的绕行路线。"""
    transfer = document['transfer']
    bad_routes = [route for route in routes if not route['delay_ok']]
    if not bad_routes:
        return None
    route = max(bad_routes, key=lambda item: item['bottleneck_idle_units'])
    tier = max(transfer['rate_tiers'])
    es, lf = transfer['earliest_start'], transfer['latest_finish']
    need = transfer['required_units']
    duration = min(lf - es, (need + tier - 1) // tier)
    run = make_run(route, tier, es, es + duration, 1)
    plan = build_plan(document, routes, [run], 'naive-delay-detour',
                      'naive_max_idle_route', 'aggregate_only',
                      note='按线路空闲总量挑选容量最大的路线，未核对端到端时延预算',
                      residual_model=residual_model)
    plan['expected_failure_kinds'] = ['route_latency']
    return plan


# ---------------------------------------------------------------------------
# 核算明细
# ---------------------------------------------------------------------------

def link_accounting(document, residual_model, plan):
    """把单个方案的夜班占用摊回在线重放切片，给出同段合计占用。

    不同方案是互斥的备选排法，因此逐方案核算，不能把多个方案的夜班占用相加。
    """
    slices = residual_model['slices']
    edge_ids = [edge['id'] for edge in document['snapshot']['spans']]
    night_used = {edge_id: [0] * document['online_plan']['window']['end'] for edge_id in edge_ids}
    if plan is not None:
        for run in plan['runs']:
            for minute in range(run['start'], run['end']):
                for span_id in run['path']:
                    night_used[span_id][minute] += run['tier']

    rows = []
    for slice_row in slices:
        for edge_id in edge_ids:
            link = slice_row['links'][edge_id]
            night_minutes = sum(1 for minute in range(slice_row['start'], slice_row['end'])
                               if night_used[edge_id][minute] > 0)
            night_peak = max((night_used[edge_id][minute]
                              for minute in range(slice_row['start'], slice_row['end'])), default=0)
            night_units = sum(night_used[edge_id][minute]
                              for minute in range(slice_row['start'], slice_row['end']))
            rows.append({
                'slice_start': slice_row['start'],
                'slice_end': slice_row['end'],
                'span': edge_id,
                'cap_mbps': link['cap'],
                'online_used_mbps': link['used'],
                'maintenance_orders': link['orders'],
                'night_peak_mbps': night_peak,
                'night_minutes': night_minutes,
                'night_units': night_units,
                'combined_peak_mbps': link['used'] + night_peak,
                'headroom_after_night_mbps': link['cap'] - link['used'] - night_peak,
            })
    return rows


def run_ledger(plans):
    ledger = []
    for plan in plans:
        if plan is None:
            continue
        for run in plan['runs']:
            ledger.append({
                'plan_id': plan['id'],
                'style': plan['style'],
                **{key: run[key] for key in (
                    'seq', 'start', 'end', 'route_id', 'role', 'path', 'tier',
                    'delay_ms', 'duration_min', 'units', 'mbit', 'mb')},
            })
    return ledger


# ---------------------------------------------------------------------------
# 顶层编排
# ---------------------------------------------------------------------------

def plan_document(document):
    """对规范化夜班输入产出完整可比方案与核算报告。"""
    replay = online_replay(document)
    residual_model = minute_residual(document, replay)
    routes = audit_routes(document, residual_model)
    aggregate = aggregate_idle(document, residual_model, routes)

    burst = solve_optimal(document, residual_model, routes, EARLY)
    spread = solve_optimal(document, residual_model, routes, RECONNECT,
                           allowed_tiers={min(document['transfer']['rate_tiers'])})

    # 若最低档单目标无解（例如最低档窗口也被暂停上限切碎），退回全档最少段。
    if spread is None:
        spread = solve_optimal(document, residual_model, routes, RECONNECT)
        if spread is not None:
            spread['style'] = 'fewest_reconnects_all_tiers'

    # 两类交付排法使用稳定的语义 ID，便于报告、API 与测试引用。
    if burst is not None:
        burst['id'] = 'burst-few-windows-full-rate'
        burst['archetype'] = 'few_windows_full_rate'
    if spread is not None:
        spread['id'] = 'spread-more-minutes-low-rate'
        spread['archetype'] = 'more_minutes_low_rate'

    naive_gaps = naive_primary_gap_plan(document, routes, residual_model)
    naive_delay = naive_delay_detour_plan(document, routes, residual_model)
    rejected = [plan for plan in (naive_gaps, naive_delay) if plan is not None
                and not plan['validation']['ok']]

    plans = [plan for plan in (burst, spread) if plan is not None]
    all_plans = plans + rejected
    feasible = burst is not None or spread is not None

    recommendation = {}
    if burst is not None:
        recommendation[EARLY] = {
            'plan_id': burst['id'],
            'metric': 'completion_min',
            'value': burst['metrics']['completion_min'],
            'run_count': burst['metrics']['run_count'],
            'label': '较早完成',
            'summary': f"满档少段排法在第 {burst['metrics']['completion_min']} 分钟完成，"
                       f"共 {burst['metrics']['run_count']} 个连接段",
        }
    if spread is not None:
        recommendation[RECONNECT] = {
            'plan_id': spread['id'],
            'metric': 'run_count',
            'value': spread['metrics']['run_count'],
            'reopen_count': spread['metrics']['reopen_count'],
            'completion_min': spread['metrics']['completion_min'],
            'label': '较少重开连接',
            'summary': f"低速铺开排法仅需 {spread['metrics']['run_count']} 个连接段"
                       f"（重开 {spread['metrics']['reopen_count']} 次），"
                       f"第 {spread['metrics']['completion_min']} 分钟完成",
        }

    accounting = {
        'run_ledger': run_ledger(all_plans),
        'link_slices': {
            plan['id']: link_accounting(document, residual_model, plan)
            for plan in all_plans
        },
        'totals': {
            'required_units': document['transfer']['required_units'],
            'required_mb': document['transfer']['volume_mb'],
            **{plan['id']: {
                'delivered_units': plan['metrics']['delivered_units'],
                'completion_min': plan['metrics']['completion_min'],
                'run_count': plan['metrics']['run_count'],
                'active_minutes': plan['metrics']['active_minutes'],
                'pause_minutes': plan['metrics']['pause_minutes'],
            } for plan in all_plans},
        },
    }

    return {
        'ruleset': NIGHT_RULESET,
        'legacy_replay_ruleset': RULESET,
        'feasible': feasible,
        'input_document': document,
        'online_view': {
            'summary': replay['summary'],
            'slices': residual_model['slices'],
        },
        'routes': routes,
        'aggregate': aggregate,
        'plans': {
            'burst': burst,
            'spread': spread,
        },
        'rejected_candidates': rejected,
        'recommendation': recommendation,
        'accounting': accounting,
    }


def online_summary(document):
    """在线业务重放汇总（阻断分钟、改道等），与夜班方案同报告查看。"""
    replay = online_replay(document)
    return replay['summary']
