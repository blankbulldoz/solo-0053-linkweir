from collections import defaultdict


class Capacity:
    def __init__(self, topology, orders):
        self.capacity = {ident: edge['capacity'] for ident, edge in topology.spans.items()}
        self.leases = topology.lease_ids
        self.orders = defaultdict(list)
        for order in orders:
            span = order['span']
            self.capacity[span] = min(self.capacity[span], order['cap'])
            self.orders[span].append(order['id'])
        self.remaining = self.capacity.copy()

    def consume(self, path, rate):
        for ident in path:
            self.remaining[ident] -= rate

    def rows(self):
        return {ident: {'cap': cap, 'used': cap - self.remaining[ident],
                        'orders': self.orders.get(ident, []),
                        'lease': ident if ident in self.leases else None}
                for ident, cap in self.capacity.items()}
