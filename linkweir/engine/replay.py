from ..domain.interval import active
from .admission import issue
from .capacity import Capacity


def run_slice(topology, snapshot, orders, bindings, begin, end):
    capacity = Capacity(topology, (order for order in orders if active(order, begin)))
    tickets = [issue(topology, capacity, demand, bindings.get(demand['id']))
               for demand in snapshot['demands'] if active(demand, begin)]
    return {'start': begin, 'end': end, 'tickets': tickets, 'links': capacity.rows()}
