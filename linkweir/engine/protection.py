"""Dual-route capacity tickets.

Each application names a primary route and a distinct backup route. A ticket is
issued for a failure scope only when the application can still be carried when
that scope fails: surviving primaries keep using post-maintenance headroom, and
the applications whose primary dies switch to backup simultaneously. Failures
are evaluated one at a time, so mutually exclusive failures may reuse the same
backup headroom. Routes may share spans (reported per application); a shared
span that fails blocks the backup structurally rather than on capacity.
"""
from collections import OrderedDict

from .. import RULESET
from ..domain.interval import active
from ..domain.maintenance import read_orders
from .topology import Topology


def _post_maintenance_capacity(topology, plan, minute):
    """Per-span headroom after every active maintenance order (minimum wins)."""
    caps = {ident: edge['capacity'] for ident, edge in topology.spans.items()}
    limiting = {ident: [] for ident in caps}
    for order in plan['orders']:
        if active(order, minute):
            span = order['span']
            if order['cap'] < caps[span]:
                caps[span] = order['cap']
            limiting[span].append(order['id'])
    return caps, limiting


def _path_delay(topology, path):
    return sum(topology.spans[ident]['delay'] for ident in path)


def _candidate_failures(topology, applications):
    span_ids, risk_ids = set(), set()
    for app in applications:
        for path in (app['primary'], app['backup']):
            span_ids.update(path)
            for ident in path:
                risk_ids.update(topology.spans[ident]['risks'])
    span_scopes = OrderedDict((ident, frozenset((ident,)))
                              for ident in sorted(span_ids))
    risk_scopes = OrderedDict(
        (risk, frozenset(ident for ident in topology.risks[risk] if ident in topology.spans))
        for risk in sorted(risk_ids))
    return span_scopes, risk_scopes


def _evaluate_slice(topology, applications, caps, dead):
    """Replay one failure against the post-maintenance per-span headroom."""
    remaining = dict(caps)
    placed = {}

    # First pass: surviving primary routes are admitted in signing order.
    for app in applications:
        if set(app['primary']) & dead:
            continue
        rate = app['rate']
        short = [ident for ident in app['primary'] if remaining[ident] < rate]
        if short:
            placed[app['id']] = {'placement': 'blocked', 'path': [],
                                 'reason': 'primary_capacity', 'limiters': short}
            continue
        for ident in app['primary']:
            remaining[ident] -= rate
        placed[app['id']] = {'placement': 'primary', 'path': list(app['primary'])}

    # Second pass: every application whose primary died switches to backup.
    # Backups are admitted together, so they compete for the same residual pool.
    for app in applications:
        record = placed.get(app['id'])
        if record is not None:
            continue
        rate = app['rate']
        backup_dead = sorted(set(app['backup']) & dead)
        if backup_dead:
            placed[app['id']] = {'placement': 'blocked', 'path': list(app['backup']),
                                 'reason': 'backup_unreachable', 'limiters': backup_dead}
            continue
        if _path_delay(topology, app['backup']) > app['limit']:
            placed[app['id']] = {'placement': 'blocked', 'path': list(app['backup']),
                                 'reason': 'backup_latency', 'limiters': []}
            continue
        short = [ident for ident in app['backup'] if remaining[ident] < rate]
        if short:
            placed[app['id']] = {'placement': 'blocked', 'path': list(app['backup']),
                                 'reason': 'backup_capacity',
                                 'limiters': short,
                                 'shortfall': {ident: remaining[ident] for ident in short}}
            continue
        for ident in app['backup']:
            remaining[ident] -= rate
        placed[app['id']] = {'placement': 'backup', 'path': list(app['backup'])}

    return [
        {**placed[app['id']], 'id': app['id'], 'rate': app['rate']}
        for app in applications
    ], remaining


def _baseline(topology, applications, caps):
    """Primary-only admission under the maintenance window; no failure applied."""
    remaining = dict(caps)
    rows = []
    for app in applications:
        rate = app['rate']
        delay = _path_delay(topology, app['primary'])
        if delay > app['limit']:
            rows.append({'id': app['id'], 'status': 'blocked', 'reason': 'primary_latency',
                         'path': list(app['primary']), 'limiters': []})
            continue
        short = [ident for ident in app['primary'] if remaining[ident] < rate]
        if short:
            rows.append({'id': app['id'], 'status': 'blocked', 'reason': 'maintenance_capacity',
                         'path': list(app['primary']), 'limiters': short,
                         'headroom': {ident: remaining[ident] for ident in short}})
            continue
        for ident in app['primary']:
            remaining[ident] -= rate
        rows.append({'id': app['id'], 'status': 'routed', 'reason': None,
                     'path': list(app['primary']),
                     'headroom': min(remaining[ident] for ident in app['primary'])})
    return rows, remaining


def _scope_rows(mode, scopes, topology, applications, caps):
    rows = []
    for scope_id, dead in scopes.items():
        decisions, remaining = _evaluate_slice(topology, applications, caps, dead)
        blocked = [row['id'] for row in decisions if row['placement'] == 'blocked']
        # Each failure starts from the same post-maintenance pool, so the same
        # backup span can be re-used across mutually exclusive failure rows.
        backup_usage = {}
        for row, app in zip(decisions, applications):
            if row['placement'] != 'backup':
                continue
            for ident in row['path']:
                backup_usage.setdefault(ident, []).append(
                    {'application': app['id'], 'rate': app['rate']})
        touched = set(dead)
        for row in decisions:
            touched.update(row['path'])
        rows.append({
            'scope': scope_id, 'mode': mode,
            'failed_spans': sorted(dead),
            'tickets': decisions,
            'issued': len(decisions) - len(blocked),
            'blocked': blocked,
            'backup_usage': {ident: sorted(users, key=lambda item: item['application'])
                             for ident, users in sorted(backup_usage.items())},
            'residual': {ident: remaining[ident] for ident in sorted(touched)},
        })
    return rows


def _coverage(applications, span_rows, risk_rows):
    """For each application, list the failure scopes it does and does not survive."""
    def collect(rows):
        per_app = {app['id']: {'survives': [], 'fails': []} for app in applications}
        for row in rows:
            for ticket in row['tickets']:
                bucket = 'fails' if ticket['placement'] == 'blocked' else 'survives'
                entry = {'scope': row['scope'], 'placement': ticket['placement'],
                         'reason': ticket.get('reason')}
                if bucket == 'fails':
                    entry['limiters'] = ticket.get('limiters', [])
                per_app[ticket['id']][bucket].append(entry)
        return per_app

    span = collect(span_rows)
    risk = collect(risk_rows)
    return {
        app['id']: {
            'span_survives': span[app['id']]['survives'],
            'span_fails': span[app['id']]['fails'],
            'risk_survives': risk[app['id']]['survives'],
            'risk_fails': risk[app['id']]['fails'],
        }
        for app in applications
    }


def _backup_reuse(rows):
    """Map each backup span to the failure scopes that draw on it.

    A span listed under several scopes is re-used across those failures; the
    scopes never occur together, so the headroom is not double-booked.
    """
    reuse = {}
    for row in rows:
        for ident, users in row['backup_usage'].items():
            reuse.setdefault(ident, []).append(
                {'scope': row['scope'], 'mode': row['mode'],
                 'applications': [user['application'] for user in users],
                 'combined_rate': sum(user['rate'] for user in users)})
    return {ident: entries for ident, entries in sorted(reuse.items())
            if len(entries) > 1}


def sign_protection_tickets(snapshot, plan, request):
    topology = Topology(snapshot)
    orders = read_orders(plan.get('orders', []), topology.spans,
                         (plan['window']['start'], plan['window']['end']))
    active_plan = {'orders': orders}
    minute = request['minute']
    caps, limiting = _post_maintenance_capacity(topology, active_plan, minute)
    applications = [dict(app) for app in request['applications']]

    for app in applications:
        app['primary_delay'] = _path_delay(topology, app['primary'])
        app['backup_delay'] = _path_delay(topology, app['backup'])
        app['latency_ok'] = (app['primary_delay'] <= app['limit']
                             and app['backup_delay'] <= app['limit'])
        app['shared_spans'] = sorted(set(app['primary']) & set(app['backup']))

    baseline, baseline_remaining = _baseline(topology, applications, caps)
    span_scopes, risk_scopes = _candidate_failures(topology, applications)
    span_rows = _scope_rows('span', span_scopes, topology, applications, caps)
    risk_rows = _scope_rows('risk', risk_scopes, topology, applications, caps)

    coverage = _coverage(applications, span_rows, risk_rows)

    return {
        'ruleset': RULESET,
        'minute': minute,
        'window': request['window'],
        'capacity': {ident: {'cap': cap, 'orders': limiting[ident]}
                     for ident, cap in sorted(caps.items())},
        'applications': applications,
        'baseline': {'tickets': baseline,
                     'remaining': {ident: baseline_remaining[ident]
                                   for ident in sorted(baseline_remaining)}},
        'span_failures': span_rows,
        'risk_failures': risk_rows,
        'coverage': coverage,
        'backup_reuse': _backup_reuse(span_rows + risk_rows),
        'summary': {
            'applications': len(applications),
            'baseline_routed': sum(1 for row in baseline if row['status'] == 'routed'),
            'span_scopes': len(span_rows),
            'risk_scopes': len(risk_rows),
            'span_fully_covered': sum(
                1 for app in applications if not coverage[app['id']]['span_fails']),
            'risk_fully_covered': sum(
                1 for app in applications if not coverage[app['id']]['risk_fails']),
        },
    }
