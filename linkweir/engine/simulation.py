from .. import RULESET
from .clock import slices
from .delta import ticket_changes
from .metrics import summarize
from .replay import run_slice
from .risks import risk_view


def simulate(snapshot, plan):
    bindings = {item['demand']: item['path'] for item in plan['bindings']}
    leases = plan['leases']
    results = []
    for start, end in slices(plan['window'], snapshot['demands'], plan['orders'], leases):
        # 基线（维护前）忽略检修作业、固定路径与短租中继，保持原拓扑可单独回放。
        base = run_slice(snapshot, (), {}, (), start, end)
        after = run_slice(snapshot, plan['orders'], bindings, leases, start, end)
        row = {'start': start, 'end': end, 'baseline': base, 'rehearsal': after,
               'changes': ticket_changes(base, after),
               'risks': risk_view(after['topology'], after),
               'baseline_risks': risk_view(base['topology'], base)}
        for side in (base, after):
            side.pop('topology')
        results.append(row)
    return {'ruleset': RULESET, 'summary': summarize(results, leases), 'slices': results,
            'leases': leases}
