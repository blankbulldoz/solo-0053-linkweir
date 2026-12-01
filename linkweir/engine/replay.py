from ..domain.interval import active
from .admission import issue
from .capacity import Capacity


def run_slice(topology, snapshot, orders, bindings, begin, end, demands=None, origins=None):
    active_orders = [order for order in orders if active(order, begin)]
    capacity = Capacity(topology, active_orders)
    if demands is None:
        demands = [demand for demand in snapshot['demands'] if active(demand, begin)]
    tickets = [issue(topology, capacity, demand, bindings.get(demand['id']))
               for demand in demands]
    if origins:
        for ticket in tickets:
            ticket['origin'] = origins.get(ticket['id'], {'kind': 'snapshot', 'rate': ticket['rate']})
    return {'start': begin, 'end': end, 'tickets': tickets, 'links': capacity.rows()}
