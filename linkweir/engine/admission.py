from .route import shortest


def issue(topology, capacity, demand, binding):
    rate = demand['rate']
    source, target = demand['source'], demand['target']
    limit = demand['limit']
    enough = lambda ident: capacity.remaining[ident] >= rate
    lease_of = lambda ident: ident if ident in topology.lease_ids else None
    basis = {'id': demand['id'], 'rate': rate, 'tier': demand['tier'], 'fixed': binding is not None}

    def leases_on(path):
        return [ident for ident in path if lease_of(ident)]

    def denied(reason, delay=None, path=(), limiters=()):
        return {**basis, 'status': 'blocked', 'reason': reason, 'delay': delay,
                'path': [], 'candidate': list(path), 'limiters': list(limiters),
                'leases': leases_on(path)}

    def accepted(delay, path):
        capacity.consume(path, rate)
        return {**basis, 'status': 'routed', 'delay': delay, 'path': list(path),
                'headroom': min(capacity.remaining[ident] for ident in path),
                'leases': leases_on(path)}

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
