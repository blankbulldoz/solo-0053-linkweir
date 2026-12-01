from ..domain.corridors import build_return_path


def _path_delay(topology, path):
    return sum(topology.spans[ident]['delay'] for ident in path)


def evaluate_corridor(topology, ledger, demand, corridor):
    """逐段判定一个通路组能否整对承载成对票。

    先逐段检查去向面和回程面的余量与时延，全部通过后才把两程所需余量作为
    一笔临时预留登记到账本；任何一段不满足则整组不合格且不登记任何预留。
    """
    outbound = list(corridor['segments'])
    inbound = build_return_path(topology, corridor)
    if inbound is None:
        return {'corridor': corridor['id'], 'feasible': False,
                'reason': 'no_return_span', 'checks': []}, []
    out_delay = _path_delay(topology, outbound)
    back_delay = _path_delay(topology, inbound)
    checks = []
    feasible = out_delay <= demand['out_limit'] and back_delay <= demand['back_limit']
    reason = None if feasible else ('out_latency' if out_delay > demand['out_limit'] else 'back_latency')
    for out_span, back_span in zip(outbound, inbound):
        out_ok = ledger.available(out_span) >= demand['out_rate']
        back_ok = ledger.available(back_span) >= demand['back_rate']
        checks.append({'segment': out_span, 'out_span': out_span, 'back_span': back_span,
                       'out_rate': demand['out_rate'], 'back_rate': demand['back_rate'],
                       'out_available': ledger.available(out_span),
                       'back_available': ledger.available(back_span),
                       'out_ok': out_ok, 'back_ok': back_ok,
                       'carried': out_ok and back_ok and feasible})
        if not out_ok or not back_ok:
            feasible = False
            reason = reason or 'capacity'
    reservations = []
    if feasible:
        for out_span, back_span in zip(outbound, inbound):
            ledger.reserve(out_span, demand['out_rate'])
            ledger.reserve(back_span, demand['back_rate'])
            reservations.append((out_span, demand['out_rate']))
            reservations.append((back_span, demand['back_rate']))
    candidate = {
        'corridor': corridor['id'], 'feasible': feasible, 'reason': reason,
        'out_path': outbound, 'back_path': inbound,
        'out_delay': out_delay, 'back_delay': back_delay,
        'total_delay': out_delay + back_delay,
        'worst_delay': max(out_delay, back_delay), 'hops': len(outbound),
        'checks': checks,
    }
    return candidate, reservations


def issue_pair(topology, ledger, demand, corridors, binding, view):
    """对一张成对票逐组评估，按值班视角选择合格对；失败则回收两程全部预留。"""
    basis = {'id': demand['id'], 'tier': demand['tier'], 'kind': 'pair',
             'out_rate': demand['out_rate'], 'back_rate': demand['back_rate'],
             'out_limit': demand['out_limit'], 'back_limit': demand['back_limit'],
             'fixed': binding is not None}
    candidates = []
    held = []
    for corridor in corridors:
        if corridor['source'] != demand['source'] or corridor['target'] != demand['target']:
            continue
        candidate, reservations = evaluate_corridor(topology, ledger, demand, corridor)
        candidates.append(candidate)
        held.extend(reservations)
    eligible = [candidate for candidate in candidates if candidate['feasible']]
    chosen = None
    if binding is not None:
        chosen = next((candidate for candidate in eligible if candidate['corridor'] == binding), None)
        if chosen is None:
            fixed = next((candidate for candidate in candidates if candidate['corridor'] == binding), None)
            reclaimed = ledger.release(held)
            return {**basis, 'status': 'blocked',
                    'reason': 'fixed_' + (fixed['reason'] if fixed else 'unreachable'),
                    'reclaimed': reclaimed, 'candidates': candidates, 'view': view.key}, None
    elif eligible:
        chosen = view.ordering(eligible)[0]
    if chosen is None:
        reclaimed = ledger.release(held)
        reasons = sorted({candidate['reason'] for candidate in candidates if not candidate['feasible']})
        return {**basis, 'status': 'blocked', 'reason': ','.join(filter(None, reasons)) or 'unreachable',
                'reclaimed': reclaimed, 'candidates': candidates, 'view': view.key}, None
    # 仅保留选中组的临时预留，先回收其它组，再把选中组两程一起提交。
    chosen_spans = set(chosen['out_path']) | set(chosen['back_path'])
    reclaimed = ledger.release([item for item in held if item[0] not in chosen_spans])
    ledger.commit(demand['id'], chosen['out_path'], demand['out_rate'])
    ledger.commit(demand['id'], chosen['back_path'], demand['back_rate'])
    ticket = {**basis, 'status': 'routed', 'corridor': chosen['corridor'],
              'out_path': chosen['out_path'], 'back_path': chosen['back_path'],
              'out_delay': chosen['out_delay'], 'back_delay': chosen['back_delay'],
              'total_delay': chosen['total_delay'], 'worst_delay': chosen['worst_delay'],
              'reclaimed_other_groups': reclaimed,
              'headroom': min(ledger.remaining[span]
                              for span in chosen['out_path'] + chosen['back_path']),
              'candidates': candidates, 'view': view.key}
    return ticket, chosen
