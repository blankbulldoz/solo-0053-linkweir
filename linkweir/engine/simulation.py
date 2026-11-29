from .. import RULESET
from .clock import slices
from .delta import ticket_changes
from .metrics import summarize
from .replay import run_slice
from .risks import risk_view
from .topology import Topology


def simulate(snapshot, plan):
    graph = Topology(snapshot)
    bindings = {item['demand']: item['path'] for item in plan['bindings']}
    results = []
    for start, end in slices(plan['window'], snapshot['demands'], plan['orders']):
        base = run_slice(graph, snapshot, (), {}, start, end)
        after = run_slice(graph, snapshot, plan['orders'], bindings, start, end)
        results.append({'start': start, 'end': end, 'baseline': base, 'rehearsal': after,
                        'changes': ticket_changes(base, after), 'risks': risk_view(graph, after),
                        'baseline_risks': risk_view(graph, base)})
    return {'ruleset': RULESET, 'summary': summarize(results), 'slices': results}
