"""双路径承载：为可并行接收的镜像业务在两片独立路径上分配整数速率。

路径对枚举在有界的简单路径集合上完成；每个路径对给出可承载的整数速率区间，
再按用户策略（两片尽量均衡 / 尽量保留某条线路余量）确定性地选出唯一分法。
"""

MAX_HOPS = 8
MAX_PATHS = 128
MAX_PAIRS = 256


def enumerate_paths(topology, source, target, capacity, limit):
    """枚举源宿之间时延不超预算、且全程尚有可用容量的简单路径。"""
    found = []

    def walk(site, path, delay, visited):
        if delay > limit or len(found) >= MAX_PATHS:
            return
        if site == target:
            found.append((delay, tuple(path)))
            return
        if len(path) >= MAX_HOPS:
            return
        for edge in topology.adjacency.get(site, ()):
            ident = edge['id']
            next_site = edge['target']
            if next_site in visited or capacity.capacity[ident] <= 0:
                continue
            walk(next_site, path + [ident], delay + edge['delay'], visited | {next_site})

    walk(source, [], 0, {source})
    found.sort(key=lambda item: (item[1], item[0]))
    return found


def _pair_bounds(pair, capacity, total, floor):
    """计算路径对上满足所有边余量与每片下限的整数 r1 区间；无可行区间返回 None。"""
    path1, path2 = pair
    low, high = floor, total - floor
    shared = set(path1) & set(path2)
    only1 = [ident for ident in path1 if ident not in shared]
    only2 = [ident for ident in path2 if ident not in shared]
    # 共享边需要同时承载两片，独占边只承载自己那一片
    for ident in shared:
        if capacity.remaining[ident] < total:
            return None
    for ident in only1:
        high = min(high, capacity.remaining[ident])
    for ident in only2:
        low = max(low, total - capacity.remaining[ident])
    if low > high:
        return None
    return low, high


def _evaluate_pair(pair, capacity, total, floor):
    bounds = _pair_bounds(pair, capacity, total, floor)
    if bounds is None:
        return None
    low, high = bounds
    return {'pair': pair, 'low': low, 'high': high, 'count': high - low + 1}


def _balance_score(r1, total):
    return abs(total - 2 * r1)


def _reserve_load(pair, r1, total, span):
    if span in pair[0]:
        return r1
    if span in pair[1]:
        return total - r1
    return 0


def _best_slice(option, total, policy):
    low, high = option['low'], option['high']
    candidates = range(low, high + 1)
    if policy['policy'] == 'reserve':
        span = policy['reserve_span']
        key = lambda r1: (_reserve_load(option['pair'], r1, total, span),
                          _balance_score(r1, total), r1)
    else:
        key = lambda r1: (_balance_score(r1, total), r1)
    return min(candidates, key=key)


def choose_split(topology, capacity, demand):
    """评估双路径承载申请，返回结构化的候选评估与签发/阻断结论（不消耗容量）。"""
    total = demand['rate']
    floor = demand['min_slice']
    limit = demand['limit']
    source, target = demand['source'], demand['target']
    policy = demand['split_policy']
    paths = enumerate_paths(topology, source, target, capacity, limit)

    latency_paths = []
    for edge_path in paths:
        delay, path = edge_path
        latency_paths.append({'path': list(path), 'delay': delay})

    pairs = []
    for i in range(len(paths)):
        for j in range(i + 1, len(paths)):
            pairs.append((paths[i][1], paths[j][1]))
            if len(pairs) >= MAX_PAIRS:
                break
        if len(pairs) >= MAX_PAIRS:
            break

    evaluations = []
    for path1, path2 in pairs:
        delay1 = next(item['delay'] for item in latency_paths if tuple(item['path']) == path1)
        delay2 = next(item['delay'] for item in latency_paths if tuple(item['path']) == path2)
        result = _evaluate_pair((path1, path2), capacity, total, floor)
        entry = {'path1': list(path1), 'path2': list(path2),
                 'delay1': delay1, 'delay2': delay2}
        if result is None:
            entry['feasible'] = False
            entry['reason'] = 'split_capacity'
        else:
            entry.update(feasible=True, low=result['low'], high=result['high'],
                         options=result['count'])
        evaluations.append(entry)

    feasible = [item for item in evaluations if item['feasible']]
    chosen = None
    if feasible:
        def pair_key(item):
            pair = (tuple(item['path1']), tuple(item['path2']))
            r1 = _best_slice({'pair': pair, 'low': item['low'], 'high': item['high']},
                             total, policy)
            if policy['policy'] == 'reserve':
                primary = _reserve_load(pair, r1, total, policy['reserve_span'])
            else:
                primary = _balance_score(r1, total)
            return (primary, _balance_score(r1, total),
                    item['delay1'] + item['delay2'], item['path1'], item['path2'], r1)

        winner = min(feasible, key=pair_key)
        pair = (tuple(winner['path1']), tuple(winner['path2']))
        r1 = _best_slice({'pair': pair, 'low': winner['low'], 'high': winner['high']},
                         total, policy)
        chosen = {'path1': winner['path1'], 'path2': winner['path2'],
                  'delay1': winner['delay1'], 'delay2': winner['delay2'],
                  'slice1': r1, 'slice2': total - r1}
    return {
        'paths': latency_paths, 'pairs': evaluations, 'policy': policy,
        'total': total, 'min_slice': floor, 'chosen': chosen,
    }
