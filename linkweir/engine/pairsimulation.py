from .. import RULESET
from .clock import slices
from .pairreplay import run_pair_slice
from .topology import Topology
from .views import VIEWS


def pair_simulation(snapshot, plan, view_key='total_latency'):
    """用指定值班视角重放成对通路票时片，输出每张票的逐组判定与每段余量。"""
    view = VIEWS[view_key]
    graph = Topology(snapshot)
    bindings = {item['demand']: item['corridor'] for item in plan.get('corridor_bindings', [])}
    rows = []
    for begin, end in slices(plan['window'], snapshot.get('pair_demands', []),
                             snapshot['demands'], plan['orders']):
        active_orders = [order for order in plan['orders']
                         if order['start'] <= begin < order['end']]
        rows.append(run_pair_slice(graph, snapshot, active_orders, bindings, begin, end, view))
    return {'ruleset': RULESET, 'view': view.key, 'view_label': view.label,
            'window': plan['window'], 'slices': rows}
