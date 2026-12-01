from .route import shortest


def issue_oneway(topology, ledger, demand):
    """单向票只在成对票扣量后的已确认余量上选路，结果再对后续业务可见。"""
    rate = demand['rate']
    basis = {'id': demand['id'], 'tier': demand['tier'], 'kind': 'oneway', 'rate': rate,
             'limit': demand['limit']}
    enough = lambda ident: ledger.available(ident) >= rate
    eligible = shortest(topology, demand['source'], demand['target'], enough)
    if eligible and eligible[0] <= demand['limit']:
        delay, path = eligible
        ledger.consume_oneway(demand['id'], path, rate)
        return {**basis, 'status': 'routed', 'path': list(path), 'delay': delay,
                'headroom': min(ledger.remaining[ident] for ident in path)}
    live = shortest(topology, demand['source'], demand['target'],
                    lambda ident: ledger.capacity[ident] > 0)
    if not live:
        return {**basis, 'status': 'blocked', 'reason': 'unreachable', 'path': []}
    delay, path = live
    if delay > demand['limit']:
        return {**basis, 'status': 'blocked', 'reason': 'latency', 'delay': delay, 'path': list(path)}
    return {**basis, 'status': 'blocked', 'reason': 'capacity', 'delay': delay,
            'path': list(path), 'limiters': [ident for ident in path if not enough(ident)]}
