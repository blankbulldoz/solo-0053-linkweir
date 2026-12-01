from .. import RULESET
from ..domain.interval import active
from ..domain.validation import InputError
from .clock import slices
from .delta import ticket_changes
from .growth import effective_demands, profile_boundaries
from .metrics import summarize
from .replay import run_slice
from .risks import risk_view
from .topology import Topology


def _slice_row(graph, snapshot, orders, bindings, demands, origins, start, end):
    base = run_slice(graph, snapshot, (), {}, start, end, demands, origins)
    after = run_slice(graph, snapshot, orders, bindings, start, end, demands, origins)
    return {'start': start, 'end': end, 'baseline': base, 'rehearsal': after,
            'changes': ticket_changes(base, after), 'risks': risk_view(graph, after),
            'baseline_risks': risk_view(graph, base)}


def _first_exhaustion(curve_slices):
    for row in curve_slices:
        links, tickets = row['rehearsal']['links'], row['rehearsal']['tickets']
        exhausted = []
        for span_id in sorted(links):
            link = links[span_id]
            carried = [ticket['id'] for ticket in tickets
                       if ticket['status'] == 'routed' and span_id in ticket['path']]
            blocked = [ticket['id'] for ticket in tickets
                       if ticket['status'] == 'blocked' and span_id in ticket['limiters']]
            saturated = link['cap'] > 0 and link['used'] == link['cap'] and carried
            closed = link['cap'] == 0 and bool(blocked)
            if saturated or closed:
                exhausted.append({'span': span_id, 'cap': link['cap'], 'used': link['used'],
                                  'orders': link['orders'], 'carried': carried, 'blocked': blocked})
        if exhausted:
            return {'minute': row['start'], 'end': row['end'], 'spans': exhausted}
    return None


def _simulate_profile(graph, snapshot, plan, profile):
    moments = profile_boundaries(profile)
    rows = []
    for start, end in slices(plan['window'], snapshot['demands'], plan['orders'],
                             profile['additions'], moments=moments):
        demands, origins = effective_demands(snapshot, profile, start)
        rows.append(_slice_row(graph, snapshot, plan['orders'],
                               {item['demand']: item['path'] for item in plan['bindings']},
                               demands, origins, start, end))
    return {'id': profile['id'], 'name': profile['name'],
            'summary': summarize(rows), 'first_exhaustion': _first_exhaustion(rows), 'slices': rows}


def simulate(snapshot, plan):
    graph = Topology(snapshot)
    if not plan['profiles']:
        bindings = {item['demand']: item['path'] for item in plan['bindings']}
        results = []
        for start, end in slices(plan['window'], snapshot['demands'], plan['orders']):
            results.append(_slice_row(graph, snapshot, plan['orders'], bindings, None, None, start, end))
        return {'ruleset': RULESET, 'summary': summarize(results), 'slices': results}
    curves = [_simulate_profile(graph, snapshot, plan, profile) for profile in plan['profiles']]
    return {'ruleset': RULESET, 'curves': curves}


def _select_profile(plan, profile_id):
    for profile in plan['profiles']:
        if profile['id'] == profile_id:
            return profile
    raise InputError('增长曲线不存在或该草案没有增长曲线')


def probe(snapshot, plan, profile_id, minute):
    """Explain one minute with the same engine used by the full replay."""
    window = plan['window']
    if not active(window, minute):
        raise InputError('时间点超出观察期')
    graph = Topology(snapshot)
    profile = _select_profile(plan, profile_id)
    demands, origins = effective_demands(snapshot, profile, minute)
    bindings = {item['demand']: item['path'] for item in plan['bindings']}
    row = _slice_row(graph, snapshot, plan['orders'], bindings, demands, origins, minute, minute + 1)
    return {'minute': minute, 'profile': {'id': profile['id'], 'name': profile['name']},
            'window': window, 'baseline': row['baseline'], 'rehearsal': row['rehearsal'],
            'changes': row['changes'], 'risks': row['risks'], 'baseline_risks': row['baseline_risks']}
