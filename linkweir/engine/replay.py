from ..domain.interval import active
from .admission import issue
from .capacity import Capacity
from .topology import Topology


def run_slice(snapshot, orders, bindings, leases, begin, end):
    live_leases = [lease for lease in leases if active(lease, begin)]
    topology = Topology(snapshot, live_leases)
    capacity = Capacity(topology, (order for order in orders if active(order, begin)))
    tickets = [issue(topology, capacity, demand, bindings.get(demand['id']))
               for demand in snapshot['demands'] if active(demand, begin)]
    return {'start': begin, 'end': end, 'topology': topology,
            'leases': [lease['id'] for lease in live_leases],
            'tickets': tickets, 'links': capacity.rows()}
