from ..domain.interval import active
from ..domain.demand import TIERS
from .pairadmission import issue_pair
from .pairledger import PairLedger
from .oneway import issue_oneway


def effective_capacity(topology, orders):
    """叠加检修限额：同一线路多个作业取最小值，限额为零即停用。"""
    caps = {ident: edge['capacity'] for ident, edge in topology.spans.items()}
    applied = {ident: [] for ident in caps}
    for order in orders:
        caps[order['span']] = min(caps[order['span']], order['cap'])
        applied[order['span']].append(order['id'])
    return caps, applied


def run_pair_slice(topology, snapshot, orders, corridor_bindings, begin, end, view):
    """一个时间片内按等级顺序签发成对票与单向票，共用同一本余量账。"""
    caps, applied = effective_capacity(topology, orders)
    ledger = PairLedger(caps)
    pairs = [demand for demand in snapshot.get('pair_demands', []) if active(demand, begin)]
    singles = [demand for demand in snapshot['demands'] if active(demand, begin)]
    queue = [('pair', TIERS.index(demand['tier']), demand['id'], demand) for demand in pairs]
    queue += [('oneway', TIERS.index(demand['tier']), demand['id'], demand) for demand in singles]
    tickets = []
    for kind, _tier, _ident, demand in sorted(queue, key=lambda item: (item[1], item[2], item[0])):
        if kind == 'pair':
            binding = corridor_bindings.get(demand['id'])
            ticket, _chosen = issue_pair(topology, ledger, demand,
                                         snapshot['corridors'], binding, view)
        else:
            ticket = issue_oneway(topology, ledger, demand)
        tickets.append(ticket)
    links = ledger.rows()
    for ident, row in links.items():
        row['orders'] = applied[ident]
    return {'start': begin, 'end': end, 'view': view.key, 'tickets': tickets, 'links': links}
