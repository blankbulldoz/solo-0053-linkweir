"""班组排程求解与独立核验。

两种搜索粒度共用同一套约束模型与精确分支定界 DFS：

- ``boundary``：开工分钟只能取场景声明的已知边界（整点网格/公布边沿/窗端），
  对应“等待到已知边界再动手”的班组调度习惯；
- ``minute``：在观察窗内逐分钟枚举候选开工，对应“按更细分钟尝试”。

区间一律按半开 ``[start, end)`` 计算重叠：``max(start) < min(end)`` 才是重叠，
端点相接合法。求解器的结论由 :func:`verify_schedule` 用独立的事件切片复算，
搜索统计（候选评估、DFS 节点、是否穷尽）随结果一起留痕。
"""
from ..domain.crew import clock_label, duration_label
from ..vault.canonical import digest

SOLVER_VERSION = 'linkweir/crew-exact-dfs-v1'
NODE_BUDGET = 2_000_000
SLOT_BUDGET = 60_000_000

CREW_RESOURCE = '__crew__'
CREW_RESOURCE_NAME = '施工班组池（同时作业组数上限）'
CREW_SHORT_NAME = '班组并发上限'


# ---------------------------------------------------------------------------
# 静态分析：把“单独安全、并行超载”这类叙事变成可核查证据
# ---------------------------------------------------------------------------

def resource_specs(scenario):
    """返回约束资源列表：班组池在前，场景声明的承载资源在后。"""
    specs = [{'id': CREW_RESOURCE, 'name': CREW_RESOURCE_NAME,
              'capacity': scenario['crew_limit'], 'unit': '组'}]
    specs.extend(scenario['resources'])
    return specs


def resource_names(scenario):
    names = {spec['id']: spec['name'] for spec in resource_specs(scenario)}
    names[CREW_RESOURCE] = CREW_SHORT_NAME
    return names


def job_demands(job):
    demands = {CREW_RESOURCE: job['crew']}
    demands.update(job['loads'])
    return demands


def analyze_resources(scenario):
    jobs = scenario['jobs']
    reports = []
    for spec in resource_specs(scenario):
        rid = spec['id']
        capacity = spec['capacity']
        users = [(job['id'], job['name'], job_demands(job).get(rid, 0))
                 for job in jobs if job_demands(job).get(rid, 0) > 0]
        solo = [{'job': jid, 'name': name, 'demand': demand, 'capacity': capacity,
                 'safe': demand <= capacity} for jid, name, demand in users]
        pair_conflicts = []
        for i, (a_id, a_name, a_load) in enumerate(users):
            for b_id, b_name, b_load in users[i + 1:]:
                combined = a_load + b_load
                if combined > capacity:
                    pair_conflicts.append({
                        'resource': rid,
                        'jobs': [a_id, b_id],
                        'names': [a_name, b_name],
                        'combined': combined,
                        'capacity': capacity,
                        'excess': combined - capacity,
                        'detail': f'{a_id}({a_load}) + {b_id}({b_load}) = {combined} '
                                  f'> {rid} 容量 {capacity}',
                    })
        reports.append({
            'id': rid, 'name': spec['name'], 'capacity': capacity, 'unit': spec['unit'],
            'solo': solo, 'pair_conflicts': pair_conflicts,
        })
    precedence = [{'from': pre, 'to': job['id']}
                  for job in jobs for pre in job['prerequisites']]
    return {'resources': reports, 'precedence': precedence}


def cpm_earliest(scenario):
    """忽略资源竞争时的最早开工/完工下界（前置链关键路径）与拓扑序。"""
    jobs = scenario['jobs']
    by_id = {job['id']: job for job in jobs}
    order = []
    seen = set()

    def visit(jid):
        if jid in seen:
            return
        seen.add(jid)
        for pre in by_id[jid]['prerequisites']:
            visit(pre)
        order.append(jid)

    for job in jobs:
        visit(job['id'])
    earliest_start = {}
    earliest_end = {}
    for jid in order:
        job = by_id[jid]
        start = job['earliest']
        for pre in job['prerequisites']:
            start = max(start, earliest_end[pre])
        earliest_start[jid] = start
        earliest_end[jid] = start + job['duration']
    return earliest_start, earliest_end, order


def _critical_chain(jid, by_id, est_end):
    chain = []
    current = jid
    while current:
        chain.append({'job': current, 'end': est_end[current]})
        preds = by_id[current]['prerequisites']
        if not preds:
            break
        current = max(preds, key=lambda p: est_end[p])
    return list(reversed(chain))


# ---------------------------------------------------------------------------
# 独立核验：对任意排法做事件切片复算
# ---------------------------------------------------------------------------

def verify_schedule(scenario, starts):
    """核验 ``{job_id: start}`` 排法，返回逐项检查、切片占用与峰值证据。"""
    jobs = scenario['jobs']
    by_id = {job['id']: job for job in jobs}
    w0, w1 = scenario['window']['start'], scenario['window']['end']
    specs = resource_specs(scenario)
    cap = {spec['id']: spec['capacity'] for spec in specs}

    missing = [job['id'] for job in jobs if starts.get(job['id']) is None]
    checks = []

    def add(code, label, ok, detail):
        checks.append({'code': code, 'label': label, 'ok': bool(ok), 'detail': detail})

    if missing:
        add('complete', '全部作业都已排定', False, f'缺少开工时刻：{"、".join(missing)}')
        return {'valid': False, 'makespan': None, 'checks': checks, 'slices': [],
                'peaks': {}, 'violations': [{'code': 'missing_start', 'jobs': missing}],
                'touch_events': []}

    intervals = {}
    for job in jobs:
        jid = job['id']
        s = starts[jid]
        if type(s) is not int:
            add('start_type', f'作业 {jid} 开工为整数分钟', False, f'收到 {s!r}')
            return {'valid': False, 'makespan': None, 'checks': checks, 'slices': [],
                    'peaks': {}, 'violations': [{'code': 'start_type', 'job': jid}],
                    'touch_events': []}
        intervals[jid] = (s, s + job['duration'])

    for job in jobs:
        jid = job['id']
        s, e = intervals[jid]
        in_window = w0 <= s and e <= w1
        add('window', f'{jid} 落在七天观察窗半开区间 [{w0},{w1})', in_window,
            f'[{s},{e}) · {clock_label(s)} → {clock_label(e)}'
            + ('' if in_window else f'；越界（窗 [{w0},{w1})）'))
        add('earliest', f'{jid} 不早于最早开工 {job["earliest"]}',
            s >= job['earliest'], f'实际开工 {s}（{clock_label(s)}）')
        deadline_ok = e <= job['deadline']
        add('deadline', f'{jid} 在截止点 {job["deadline"]} 前完成', deadline_ok,
            f'实际完工 {e}（{clock_label(e)}），截止 {job["deadline"]}'
            + ('' if deadline_ok else f'；超出 {e - job["deadline"]} 分钟'))
        for pre in job['prerequisites']:
            ps, pe = intervals[pre]
            ok = s >= pe
            add('precedence', f'{jid} 在前置 {pre} 完成后开工', ok,
                f'{pre} 结束于 {pe}；{jid} 开工于 {s}'
                + (f'；端点相接（{pe} == {s}）符合半开约定' if s == pe else
                   '' if ok else f'；违反前置，提前 {pe - s} 分钟'))

    points = {w0, w1}
    for s, e in intervals.values():
        if w0 <= s <= w1:
            points.add(s)
        if w0 <= e <= w1:
            points.add(e)
    points = sorted(points)
    slices = []
    violations = []
    peaks = {rid: {'used': 0, 'capacity': cap[rid], 'at': None} for rid in cap}

    for left, right in zip(points, points[1:]):
        if right <= left:
            continue
        active = [jid for jid, (s, e) in intervals.items() if s <= left < e]
        if not active:
            continue
        usage = {rid: sum(job_demands(by_id[jid]).get(rid, 0) for jid in active)
                 for rid in cap}
        for rid, used in usage.items():
            if used > peaks[rid]['used']:
                peaks[rid] = {'used': used, 'capacity': cap[rid], 'at': [left, right]}
        slices.append({'start': left, 'end': right, 'active': active,
                       'resources': {rid: {'used': usage[rid], 'capacity': cap[rid]}
                                     for rid in cap}})

        crew_used = usage[CREW_RESOURCE]
        if crew_used > scenario['crew_limit']:
            violations.append({'code': 'crew_limit', 'resource': CREW_RESOURCE,
                              'start': left, 'end': right, 'used': crew_used,
                              'capacity': scenario['crew_limit'], 'jobs': active,
                              'detail': f'[{left},{right}) 同时 {crew_used} 组作业，'
                                        f'超过上限 {scenario["crew_limit"]}'})
        for spec in scenario['resources']:
            rid = spec['id']
            used = usage[rid]
            if used > spec['capacity']:
                contributions = [{'job': jid, 'load': job_demands(by_id[jid]).get(rid, 0)}
                                 for jid in active if job_demands(by_id[jid]).get(rid, 0)]
                violations.append({'code': 'resource_capacity', 'resource': rid,
                                   'start': left, 'end': right, 'used': used,
                                   'capacity': spec['capacity'], 'jobs': active,
                                   'contributions': contributions,
                                   'detail': f'[{left},{right}) {rid} 占用 {used} '
                                             f'> 容量 {spec["capacity"]}，贡献 {contributions}'})

    crew_peak = peaks[CREW_RESOURCE]
    add('crew_limit', f'同时作业组数不超过 {scenario["crew_limit"]}',
        crew_peak['used'] <= scenario['crew_limit'],
        f'峰值 {crew_peak["used"]} 组'
        + (f'，峰值切片 [{crew_peak["at"][0]},{crew_peak["at"][1]})' if crew_peak['at'] else ''))
    for spec in scenario['resources']:
        rid = spec['id']
        peak = peaks[rid]
        add('resource_capacity', f'{rid} 逐切片占用不超过容量 {spec["capacity"]}',
            peak['used'] <= spec['capacity'],
            f'峰值 {peak["used"]} / {spec["capacity"]}'
            + (f'，峰值切片 [{peak["at"][0]},{peak["at"][1]})' if peak['at'] else '（无占用）'))

    touch_events = []
    ids = list(intervals)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            sa, ea = intervals[a]
            sb, eb = intervals[b]
            if ea == sb:
                touch_events.append({'at': ea, 'ends': a, 'starts': b,
                                     'detail': f'{a} 于 {ea} 结束、{b} 同时开工；半开区间不相叠'})
            elif eb == sa:
                touch_events.append({'at': sa, 'ends': b, 'starts': a,
                                     'detail': f'{b} 于 {sa} 结束、{a} 同时开工；半开区间不相叠'})

    valid = all(check['ok'] for check in checks)
    makespan = max(e for _, e in intervals.values())
    return {'valid': valid, 'makespan': makespan, 'checks': checks, 'slices': slices,
            'peaks': peaks, 'violations': violations, 'touch_events': touch_events}


# ---------------------------------------------------------------------------
# 精确求解：候选起点 DFS + 增量容量 + 分支定界
# ---------------------------------------------------------------------------

def _candidate_lists(scenario, strategy, est_start, latest_start):
    candidates = {}
    for job in scenario['jobs']:
        jid = job['id']
        lo = max(job['earliest'], est_start[jid])
        hi = min(scenario['window']['end'] - job['duration'],
                 job['deadline'] - job['duration'],
                 latest_start[jid])
        if strategy == 'boundary':
            candidates[jid] = [t for t in scenario['boundaries'] if lo <= t <= hi]
        else:
            candidates[jid] = list(range(lo, hi + 1)) if hi >= lo else []
    return candidates


def latest_start_bounds(scenario, order, by_id):
    """沿前置 DAG 反向传播截止点，得到每个作业的最迟开工（合法上界）。"""
    successors = {job['id']: [] for job in scenario['jobs']}
    for job in scenario['jobs']:
        for pre in job['prerequisites']:
            successors[pre].append(job['id'])
    latest_end = {jid: by_id[jid]['deadline'] for jid in by_id}
    for jid in reversed(order):
        for succ in successors[jid]:
            latest_start_succ = latest_end[succ] - by_id[succ]['duration']
            latest_end[jid] = min(latest_end[jid], latest_start_succ)
    return {jid: latest_end[jid] - by_id[jid]['duration'] for jid in by_id}


def _check_placement(plan, start, duration, w0):
    """逐分钟检查半开区间 [start, start+duration) 的全部资源限额。

    ``plan`` 为 ``(resource_id, demand, occupancy_array, capacity)`` 列表。
    命中冲突返回 ``(rid, minute, used, demand, capacity)``，否则 None。
    """
    end = start + duration
    for rid, demand, arr, capacity in plan:
        for minute in range(start, end):
            used = arr[minute - w0]
            if used + demand > capacity:
                return rid, minute, used, demand, capacity
    return None


def _apply(job, start, scenario, occ, demands, delta):
    w0 = scenario['window']['start']
    for rid, demand in demands[job['id']].items():
        if demand <= 0:
            continue
        arr = occ[rid]
        for minute in range(start, start + job['duration']):
            arr[minute - w0] += demand * delta


def _plan_for(job, occ, cap, demands):
    return [(rid, demand, occ[rid], cap[rid])
            for rid, demand in demands[job['id']].items() if demand > 0]


def _greedy_seed(order, scenario, candidates, occ, demands, cap):
    """确定性 ASAP 列表调度，给分支定界一个紧的初始上界。"""
    w0 = scenario['window']['start']
    by_id = {job['id']: job for job in scenario['jobs']}
    plans = {jid: _plan_for(by_id[jid], occ, cap, demands) for jid in order}
    starts = {}
    for jid in order:
        job = by_id[jid]
        pred_ready = job['earliest']
        for pre in job['prerequisites']:
            pred_ready = max(pred_ready, starts[pre] + by_id[pre]['duration'])
        chosen = None
        for s in candidates[jid]:
            if s < pred_ready:
                continue
            if _check_placement(plans[jid], s, job['duration'], w0) is None:
                chosen = s
                break
        if chosen is None:
            return None
        _apply(job, chosen, scenario, occ, demands, +1)
        starts[jid] = chosen
    return starts


def _explain_basis(job, start, starts, scenario, strategy, candidates):
    """对照最终排法回放候选扫描，给出可审计的开工锚点说明。

    区分 ``cap_earliest``（固定其余作业后任意分钟的最早可行点）与
    ``allowed_earliest``（当前策略候选集内的最早可行点）。
    """
    by_id = {j['id']: j for j in scenario['jobs']}
    w0, w1 = scenario['window']['start'], scenario['window']['end']
    horizon = w1 - w0
    names = resource_names(scenario)
    cap = {spec['id']: spec['capacity'] for spec in resource_specs(scenario)}
    demands = {j['id']: job_demands(j) for j in scenario['jobs']}

    pred_ready = job['earliest']
    pred_anchor = None
    for pre in job['prerequisites']:
        pre_end = starts[pre] + by_id[pre]['duration']
        if pre_end > pred_ready:
            pred_ready = pre_end
            pred_anchor = pre

    occ = {rid: [0] * horizon for rid in cap}
    for jid, s in starts.items():
        if jid == job['id']:
            continue
        _apply(by_id[jid], s, scenario, occ, demands, +1)
    plan = _plan_for(job, occ, cap, demands)
    duration = job['duration']

    def first_feasible(points):
        for s in points:
            if s < pred_ready:
                continue
            if _check_placement(plan, s, duration, w0) is None:
                return s
        return None

    cap_earliest = first_feasible(range(pred_ready, w1 - duration + 1))
    allowed_earliest = first_feasible(candidates[job['id']])

    def blocker_text(probe_start):
        conflict = _check_placement(plan, probe_start, duration, w0)
        if conflict is None:
            return None
        rid, minute, used, adding, capacity = conflict
        return (f'{names.get(rid, rid)} 在分钟 {minute} 已有 {used}，'
                f'再加 {adding} 将达 {used + adding} > 容量 {capacity}')

    releases = []
    for spec in scenario['resources']:
        rid = spec['id']
        if job_demands(job).get(rid, 0) <= 0:
            continue
        for other in scenario['jobs']:
            if other['id'] == job['id']:
                continue
            if job_demands(other).get(rid, 0) <= 0:
                continue
            other_end = starts[other['id']] + by_id[other['id']]['duration']
            if other_end == cap_earliest and starts[other['id']] < cap_earliest:
                releases.append(f'{rid} 随 {other["id"]} 于 {cap_earliest} 释放')

    if start == allowed_earliest and start == cap_earliest:
        if pred_anchor is not None and pred_ready > job['earliest'] and start == pred_ready:
            return f'前置 {pred_anchor} 完工边界 {pred_ready}（半开端点相接即可开工）'
        if start == job['earliest'] and pred_ready <= job['earliest']:
            return f'最早开工边界 {job["earliest"]}'
        if start > pred_ready:
            reason = blocker_text(start - 1)
            if reason:
                tail = '；'.join(releases)
                return (f'重叠限额使 {start - 1} 分钟仍不可开工（{reason}），'
                        f'故最早可行开工为 {start}' + (f'；{tail}（半开相接）' if tail else ''))
        return f'当前粒度下最早可行开工 {start}'

    if strategy == 'boundary' and start == allowed_earliest:
        base = cap_earliest if cap_earliest is not None else pred_ready
        wait = start - base
        tail = '；'.join(releases)
        text = (f'容量与前置在 {base} 分钟已允许开工'
                + (f'（{tail}）' if tail else '')
                + f'，但“只在已知边界开工”下 {base} 之后的第一个公布边界是 {start}'
                + (f'，因此等待 {wait} 分钟' if wait > 0 else ''))
        return text

    return (f'搜索在全局最优排法中选定开工 {start}；固定其余作业时，'
            f'当前粒度最早可放在 {allowed_earliest}（不限边界时为 {cap_earliest}）')


def _result_core(result):
    return {k: result[k] for k in
            ('strategy', 'rule_version', 'input_digest', 'feasible', 'optimal',
             'makespan', 'schedule', 'verification', 'reasons', 'search', 'trace')}


def solve_crew(scenario, strategy='minute'):
    if strategy not in ('minute', 'boundary'):
        raise ValueError(f'未知求解策略：{strategy}')
    input_hash = digest(scenario)
    w0, w1 = scenario['window']['start'], scenario['window']['end']
    horizon = w1 - w0
    by_id = {job['id']: job for job in scenario['jobs']}
    est_start, est_end, order = cpm_earliest(scenario)
    latest_start = latest_start_bounds(scenario, order, by_id)
    analysis = analyze_resources(scenario)
    common = {'strategy': strategy, 'rule_version': SOLVER_VERSION,
             'input_digest': input_hash, 'analysis': analysis}

    reasons = []
    for report in analysis['resources']:
        for solo in report['solo']:
            if not solo['safe']:
                reasons.append({
                    'code': 'resource_capacity_below_job',
                    'message': f"作业 {solo['job']} 单独占用 {report['id']} {solo['demand']} "
                               f"已超过容量 {report['capacity']}，任何排法都无法承载",
                    'evidence': solo,
                })
    for job in scenario['jobs']:
        if est_end[job['id']] > job['deadline']:
            reasons.append({
                'code': 'deadline_unreachable',
                'message': f"作业 {job['id']} 沿前置链最早 {est_end[job['id']]} 分钟完工，"
                           f"晚于截止点 {job['deadline']}",
                'evidence': {'job': job['id'], 'earliest_end': est_end[job['id']],
                              'deadline': job['deadline'],
                              'chain': _critical_chain(job['id'], by_id, est_end)},
            })

    candidates = _candidate_lists(scenario, strategy, est_start, latest_start)
    demands = {job['id']: job_demands(job) for job in scenario['jobs']}
    cap = {spec['id']: spec['capacity'] for spec in resource_specs(scenario)}
    occ = {rid: [0] * horizon for rid in cap}
    plans = {jid: _plan_for(by_id[jid], occ, cap, demands) for jid in order}

    # 全局合法下界：前置关键路径 + 各资源“需求分钟总量 / 容量”。
    global_lb = max(est_end.values())
    for rid, capacity in cap.items():
        work = sum(job['duration'] * demands[jid].get(rid, 0) for jid in by_id)
        if work:
            global_lb = max(global_lb, w0 + (work + capacity - 1) // capacity)

    stats = {'strategy': strategy,
             'granularity_minutes': 1 if strategy == 'minute' else None,
             'boundary_points': len(scenario['boundaries']) if strategy == 'boundary' else None,
             'candidate_points': sum(len(v) for v in candidates.values()),
             'nodes': 0, 'probes': 0, 'slot_checks': 0, 'placements': 0,
             'pruned': 0, 'budget': NODE_BUDGET, 'exhausted': False, 'truncated': False}

    def finish(result):
        result['result_hash'] = digest(_result_core(result))
        return result

    if reasons:
        return finish({'feasible': False, 'optimal': False, 'makespan': None,
                       'makespan_label': None, 'schedule': None, 'verification': None,
                       'reasons': reasons, 'search': stats, 'trace': [], **common})

    greedy_starts = _greedy_seed(order, scenario, candidates, occ, demands, cap)
    for arr in occ.values():
        for i in range(horizon):
            arr[i] = 0
    best_starts = dict(greedy_starts) if greedy_starts else None
    best_makespan = (max(greedy_starts[j] + by_id[j]['duration'] for j in order)
                     if greedy_starts else None)

    starts = {}
    budget_hit = False

    def lower_bound(next_index):
        lb = global_lb
        for jid, s in starts.items():
            lb = max(lb, s + by_id[jid]['duration'])
        for jid in order[next_index:]:
            job = by_id[jid]
            earliest = job['earliest']
            for pre in job['prerequisites']:
                if pre in starts:
                    earliest = max(earliest, starts[pre] + by_id[pre]['duration'])
                else:
                    earliest = max(earliest, est_end[pre])
            lb = max(lb, earliest + job['duration'])
        return lb

    def deadline_consistent(index):
        """当前已分配状态下，任一未排作业沿前置最早完工仍须不晚于截止点。"""
        for jid in order[index:]:
            job = by_id[jid]
            earliest = job['earliest']
            for pre in job['prerequisites']:
                if pre in starts:
                    earliest = max(earliest, starts[pre] + by_id[pre]['duration'])
                else:
                    earliest = max(earliest, est_end[pre])
            if earliest + job['duration'] > job['deadline']:
                return False
        return True

    def branch_lb(index, jid, s):
        """把当前作业暂定在 s 时，整个排法完工时间的合法下界（随 s 单调不减）。"""
        lb = global_lb
        lb = max(lb, s + by_id[jid]['duration'])
        for x, sx in starts.items():
            lb = max(lb, sx + by_id[x]['duration'])
        job = by_id[jid]
        for k in order[index + 1:]:
            kjob = by_id[k]
            earliest = kjob['earliest']
            for pre in kjob['prerequisites']:
                if pre == jid:
                    earliest = max(earliest, s + job['duration'])
                elif pre in starts:
                    earliest = max(earliest, starts[pre] + by_id[pre]['duration'])
                else:
                    earliest = max(earliest, est_end[pre])
            lb = max(lb, earliest + kjob['duration'])
        return lb

    def dfs(index):
        nonlocal best_starts, best_makespan, budget_hit
        stats['nodes'] += 1
        if stats['nodes'] > NODE_BUDGET or stats['slot_checks'] > SLOT_BUDGET:
            budget_hit = True
            return
        if index == len(order):
            makespan = max(starts[jid] + by_id[jid]['duration'] for jid in order)
            if best_makespan is None or makespan < best_makespan:
                best_makespan = makespan
                best_starts = dict(starts)
            return
        if not deadline_consistent(index):
            stats['pruned'] += 1
            return

        jid = order[index]
        job = by_id[jid]
        pred_ready = job['earliest']
        for pre in job['prerequisites']:
            if pre in starts:
                pred_ready = max(pred_ready, starts[pre] + by_id[pre]['duration'])
        slot_span = job['duration'] * sum(1 for demand in demands[jid].values() if demand > 0)
        plan = plans[jid]

        for s in candidates[jid]:
            if s < pred_ready:
                continue
            end = s + job['duration']
            if best_makespan is not None and end > best_makespan:
                break
            # 单调下界剪枝：该起点及更晚起点都不可能刷新当前最优。
            if best_makespan is not None and branch_lb(index, jid, s) >= best_makespan:
                stats['pruned'] += 1
                break
            stats['probes'] += 1
            if _check_placement(plan, s, job['duration'], w0) is not None:
                continue
            stats['placements'] += 1
            stats['slot_checks'] += slot_span
            _apply(job, s, scenario, occ, demands, +1)
            starts[jid] = s
            if best_makespan is None or lower_bound(index + 1) < best_makespan:
                dfs(index + 1)
            else:
                stats['pruned'] += 1
            del starts[jid]
            _apply(job, s, scenario, occ, demands, -1)
            if budget_hit:
                return

    dfs(0)
    stats['truncated'] = budget_hit
    stats['exhausted'] = not budget_hit

    if best_starts is None:
        reasons.append({
            'code': 'no_feasible_schedule',
            'message': f"在 {strategy} 粒度候选开工集合内搜索 {stats['nodes']} 个节点、"
                       f"{stats['probes']} 个候选后仍无可行排法；通常是截止点、前置链与"
                       '重叠限额共同收紧所致',
            'evidence': {'search': dict(stats)},
        })
        return finish({'feasible': False, 'optimal': False, 'makespan': None,
                       'makespan_label': None, 'schedule': None, 'verification': None,
                       'reasons': reasons, 'search': stats, 'trace': [], **common})

    verification = verify_schedule(scenario, best_starts)
    if not verification['valid']:
        reasons.append({'code': 'verification_failed',
                        'message': '搜索返回的排法未通过独立核验',
                        'evidence': verification['violations']})

    assignments = []
    for jid in sorted(best_starts, key=lambda x: (best_starts[x], x)):
        job = by_id[jid]
        s = best_starts[jid]
        e = s + job['duration']
        assignments.append({
            'id': jid, 'name': job['name'], 'start': s, 'end': e,
            'duration': job['duration'], 'earliest': job['earliest'],
            'deadline': job['deadline'], 'prerequisites': job['prerequisites'],
            'loads': job['loads'], 'crew': job['crew'],
            'start_label': clock_label(s), 'end_label': clock_label(e),
            'duration_label': duration_label(job['duration']),
            'basis': _explain_basis(job, s, best_starts, scenario, strategy, candidates),
        })
    trace = [{'step': i + 1, 'id': jid, 'name': by_id[jid]['name'],
              'start': best_starts[jid],
              'end': best_starts[jid] + by_id[jid]['duration'],
              'interval': f"[{best_starts[jid]},{best_starts[jid] + by_id[jid]['duration']})",
              'basis': _explain_basis(by_id[jid], best_starts[jid], best_starts,
                                      scenario, strategy, candidates)}
             for i, jid in enumerate(order) if jid in best_starts]

    makespan = max(a['end'] for a in assignments)
    optimal = stats['exhausted'] and verification['valid']
    return finish({
        'feasible': verification['valid'],
        'optimal': optimal,
        'makespan': makespan,
        'makespan_label': clock_label(makespan),
        'schedule': {'assignments': assignments},
        'verification': verification,
        'reasons': reasons,
        'search': stats,
        'trace': trace,
        **common,
    })


def compare_strategies(scenario):
    """同一四柱场景分别跑边界法与分钟法，给出完工差与证据对照。"""
    boundary = solve_crew(scenario, 'boundary')
    minute = solve_crew(scenario, 'minute')
    if boundary['feasible'] and minute['feasible']:
        delta = boundary['makespan'] - minute['makespan']
        if delta > 0:
            conclusion = (
                f"分钟细搜最优完工 {minute['makespan']} 分钟（{minute['makespan_label']}）；"
                f"仅在 {len(scenario['boundaries'])} 个已知边界开工的最优排法完工 "
                f"{boundary['makespan']} 分钟（{boundary['makespan_label']}）；"
                f"细搜提前 {delta} 分钟（{duration_label(delta)}）。"
                '两种排法均通过全部半开区间与重叠限额检验。')
        else:
            conclusion = (
                f"两种粒度得到相同最优完工 {minute['makespan']} 分钟；差异主要在审计痕迹："
                f"分钟法评估 {minute['search']['probes']} 个候选开工，"
                f"边界法评估 {boundary['search']['probes']} 个，边界轨迹更短、每个开工都对应公布边沿。")
    else:
        delta = None
        conclusion = '至少一种粒度未找到可行排法，请查看 reasons 中的可核查原因。'
    return {'rule_version': SOLVER_VERSION, 'input_digest': digest(scenario),
            'window': scenario['window'], 'crew_limit': scenario['crew_limit'],
            'analysis': analyze_resources(scenario),
            'boundary': boundary, 'minute': minute,
            'delta_minutes': delta, 'conclusion': conclusion}
