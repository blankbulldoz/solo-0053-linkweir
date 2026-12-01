from .route import shortest
from .split import _best_slice, choose_split


def issue(topology, capacity, demand, binding):
    rate = demand['rate']
    source, target = demand['source'], demand['target']
    limit = demand['limit']
    kind = demand.get('kind', 'single')
    basis = {'id': demand['id'], 'rate': rate, 'tier': demand['tier'],
             'fixed': binding is not None, 'kind': kind}

    def denied(reason, delay=None, path=(), limiters=(), **extra):
        return {**basis, 'status': 'blocked', 'reason': reason, 'delay': delay,
                'path': list(path), 'candidate': list(path), 'limiters': list(limiters), **extra}

    def accepted(delay, path):
        capacity.consume(path, rate)
        return {**basis, 'status': 'routed', 'delay': delay, 'path': list(path),
                'headroom': min(capacity.remaining[ident] for ident in path)}

    if kind == 'split':
        return issue_split(topology, capacity, demand, binding, basis, denied)

    enough = lambda ident: capacity.remaining[ident] >= rate
    if binding is not None:
        delay = sum(topology.spans[ident]['delay'] for ident in binding)
        if delay > limit:
            return denied('fixed_latency', delay, binding)
        limiters = [ident for ident in binding if not enough(ident)]
        if limiters:
            return denied('fixed_capacity', delay, binding, limiters)
        return accepted(delay, binding)
    eligible = shortest(topology, source, target, enough)
    if eligible and eligible[0] <= limit:
        return accepted(*eligible)
    live = shortest(topology, source, target, lambda ident: capacity.capacity[ident] > 0)
    if not live:
        return denied('unreachable')
    delay, path = live
    if delay > limit:
        return denied('latency', delay, path)
    return denied('capacity', delay, path, [ident for ident in path if not enough(ident)])


def accept_split(capacity, basis, demand, chosen, plan, fixed):
    total = demand['rate']
    r1, r2 = chosen['slice1'], chosen['slice2']
    path1, path2 = chosen['path1'], chosen['path2']
    capacity.consume(path1, r1)
    capacity.consume(path2, r2)
    headroom = min(capacity.remaining[ident] for ident in set(path1) | set(path2))
    return {**basis, 'status': 'routed', 'fixed': fixed,
            'delay': max(chosen['delay1'], chosen['delay2']),
            'path': list(path1), 'paths': [list(path1), list(path2)],
            'slices': [r1, r2], 'headroom': headroom, 'split': plan,
            'chosen': chosen}


def issue_split(topology, capacity, demand, binding, basis, denied):
    total = demand['rate']
    floor = demand['min_slice']
    limit = demand['limit']

    if binding is not None:
        legs = binding
        delays = [sum(topology.spans[ident]['delay'] for ident in leg) for leg in legs]
        if any(delay > limit for delay in delays):
            return denied('fixed_latency', max(delays), legs[0],
                          candidate=[list(leg) for leg in legs])
        limiters = [ident for leg in legs for ident in leg if capacity.remaining[ident] < floor]
        for ident in set(legs[0]) & set(legs[1]):
            if capacity.remaining[ident] < total and ident not in limiters:
                limiters.append(ident)
        if limiters:
            return denied('fixed_capacity', max(delays), legs[0], sorted(set(limiters)),
                          candidate=[list(leg) for leg in legs])
        plan = choose_split(topology, capacity, demand)
        bound = (tuple(legs[0]), tuple(legs[1]))
        match = next((item for item in plan['pairs']
                      if (tuple(item['path1']), tuple(item['path2'])) == bound), None)
        if match is None or not match['feasible']:
            return denied('fixed_capacity', max(delays), legs[0], sorted(set(limiters)),
                          candidate=[list(leg) for leg in legs], split=plan)
        r1 = _best_slice({'pair': bound, 'low': match['low'], 'high': match['high']},
                         total, demand['split_policy'])
        chosen = {'path1': list(legs[0]), 'path2': list(legs[1]),
                  'delay1': delays[0], 'delay2': delays[1],
                  'slice1': r1, 'slice2': total - r1}
        return accept_split(capacity, basis, demand, chosen, plan, fixed=True)

    plan = choose_split(topology, capacity, demand)
    if not plan['paths']:
        return denied('unreachable', split=plan)
    feasible = [item for item in plan['pairs'] if item['feasible']]
    if not feasible:
        candidate = min(plan['paths'], key=lambda item: (item['delay'], item['path']))
        return denied('split_capacity', candidate['delay'], candidate['path'], split=plan)
    return accept_split(capacity, basis, demand, plan['chosen'], plan, fixed=False)
