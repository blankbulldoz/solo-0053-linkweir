"""Pick start minutes for a maintenance chain whose lengths and gaps are fixed.

Each step keeps its offset from the chain start, so moving the start shifts all
step boundaries together.  Minute counts can only change slope when a step
boundary crosses a demand or fixed-order boundary.  Between two such starts the
set of active steps in every elementary interval stays the same and the three
counts are linear in the start.  The planner replays only the first minute of
each run (plus the next one to measure the slope), solves the linear pieces for
safety and for the wait-limited optimum, and caches slice shapes that repeat,
so a seven-day window costs a handful of replays rather than one per minute.
"""
from itertools import pairwise

from .replay import run_slice
from .topology import Topology

NAMES = ('gold', 'rerouted', 'blocked')


def _fixed_marks(snapshot, plan):
    start, end = plan['window']['start'], plan['window']['end']
    marks = {start, end}
    for row in list(snapshot['demands']) + list(plan['orders']):
        for value in (row['start'], row['end']):
            if start < value < end:
                marks.add(value)
    return marks


def _counts(baseline, outcome):
    gold = rerouted = blocked = 0
    before = {ticket['id']: ticket for ticket in baseline['tickets']}
    for ticket in outcome['tickets']:
        old = before[ticket['id']]
        if old['status'] == 'routed' and ticket['status'] == 'blocked':
            blocked += 1
            if ticket['tier'] == 'gold':
                gold += 1
        elif old['status'] == 'routed' and ticket['status'] == 'routed' and old['path'] != ticket['path']:
            rerouted += 1
    return gold, rerouted, blocked


class Exact:
    """Replay one start, memoising slice shapes shared by many starts."""

    def __init__(self, snapshot, plan):
        self.snapshot = snapshot
        self.plan = plan
        self.graph = Topology(snapshot)
        self.bindings = {row['demand']: row['path'] for row in plan['bindings']}
        self.fixed = _fixed_marks(snapshot, plan)
        self.shapes = {}
        self.outcomes = {}
        self.replays = 0
        self.hits = 0

    def orders(self, chain, start):
        rows = list(self.plan['orders'])
        for index, step in enumerate(chain['steps']):
            begin = start + step['offset']
            rows.append({'id': f"candidate-{index + 1}", 'name': f"候选步骤 {index + 1}",
                         'span': step['span'], 'cap': step['cap'],
                         'start': begin, 'end': begin + step['minutes']})
        return rows

    def measure(self, chain, start):
        steps = chain['steps']
        marks = set(self.fixed)
        for step in steps:
            marks.add(start + step['offset'])
            marks.add(start + step['offset'] + step['minutes'])
        marks = sorted(marks)
        orders = self.orders(chain, start)
        fixed = orders[:len(self.plan['orders'])]
        totals = [0, 0, 0]
        for begin, end in pairwise(marks):
            if end <= begin:
                continue
            active = tuple(index for index, step in enumerate(steps)
                           if start + step['offset'] <= begin
                           and end <= start + step['offset'] + step['minutes'])
            demands = tuple(demand['id'] for demand in self.snapshot['demands']
                            if demand['start'] <= begin < demand['end'])
            live = tuple(index for index, order in enumerate(self.plan['orders'])
                         if order['start'] <= begin < order['end'])
            key = (active, live, demands)
            if key not in self.shapes:
                self.shapes[key] = run_slice(self.graph, self.snapshot, (), {}, begin, end)
                self.replays += 1
            if key not in self.outcomes:
                chosen = [fixed[index] for index in live] + [orders[len(fixed) + index] for index in active]
                self.outcomes[key] = run_slice(self.graph, self.snapshot, chosen, self.bindings, begin, end)
            else:
                self.hits += 1
            counts = _counts(self.shapes[key], self.outcomes[key])
            for position in range(3):
                totals[position] += counts[position] * (end - begin)
        return {'start': start, 'gold': totals[0], 'rerouted': totals[1], 'blocked': totals[2]}


def _boundaries(snapshot, plan, chain, low, high):
    """Starts at which any step boundary meets a fixed boundary, plus sentinels."""
    fixed = _fixed_marks(snapshot, plan)
    points = {low, high + 1}
    for step in chain['steps']:
        for offset in (step['offset'], step['offset'] + step['minutes']):
            for boundary in fixed:
                point = boundary - offset
                if low < point <= high:
                    points.add(point)
    return sorted(points)


def _runs(snapshot, plan, chain, low, high):
    edges = _boundaries(snapshot, plan, chain, low, high)
    return [(low_of, high_of - 1) for low_of, high_of in pairwise(edges)]


def _piece(exact, chain, low_of, high_of):
    left = exact.measure(chain, low_of)
    if high_of == low_of:
        return {'low': low_of, 'high': high_of, 'left': left, 'slope': {name: 0 for name in NAMES}}
    right = exact.measure(chain, low_of + 1)
    slope = {name: right[name] - left[name] for name in NAMES}
    if high_of - low_of >= 2:
        last = exact.measure(chain, high_of)
        if any(left[name] + slope[name] * (high_of - low_of) != last[name] for name in NAMES):
            raise AssertionError('线段的斜率发生变化，断裂分钟覆盖不全')
    return {'low': low_of, 'high': high_of, 'left': left, 'slope': slope}


def _at(piece, start):
    return {name: piece['left'][name] + piece['slope'][name] * (start - piece['low'])
            for name in NAMES}


def _safe_span(piece, floor):
    """Interval of starts in this piece whose gold count is zero."""
    low, high = max(piece['low'], floor), piece['high']
    if low > high:
        return None
    left, slope = piece['left']['gold'], piece['slope']['gold']
    value = left + slope * (low - piece['low'])
    if slope == 0:
        return (low, high) if value == 0 else None
    if slope > 0:
        if value > 0:
            return None
        top = min(high, piece['low'] + (-left) // slope)
        return None if top < low else (low, top)
    if value == 0:
        return (low, high)
    steps = (value + (-slope) - 1) // (-slope)
    start = low + steps
    return None if start > high else (start, high)


def plan_starts(snapshot, plan, chain):
    low, high = chain['range']['start'], chain['range']['end']
    exact = Exact(snapshot, plan)
    pieces = [_piece(exact, chain, low_of, high_of)
              for low_of, high_of in _runs(snapshot, plan, chain, low, high)]
    earliest = None
    for piece in pieces:
        span = _safe_span(piece, low)
        if span is None:
            continue
        start = span[0]
        if earliest is None or start < earliest['start']:
            earliest = {**_at(piece, start), 'start': start}
    if earliest is None:
        raise LookupError('可选区间内没有不丢失金级业务的起点')
    ceiling = min(high, earliest['start'] + chain['wait'])
    best = None
    for piece in pieces:
        if piece['high'] < earliest['start'] or piece['low'] > ceiling:
            continue
        floor = max(piece['low'], earliest['start'])
        margin = min(piece['high'], ceiling)
        span = _safe_span(piece, floor)
        if span is not None:
            points = {max(span[0], floor), min(span[1], margin)}
        else:
            points = {floor, margin}
        for start in sorted(points):
            row = {**_at(piece, start), 'start': start}
            if row['gold'] != 0:
                continue
            if best is None or (row['rerouted'], row['start']) < (best['rerouted'], best['start']):
                best = row
    return {
        'length': chain['length'],
        'range': chain['range'],
        'wait': chain['wait'],
        'earliest': earliest,
        'wait_limited': best,
        'pieces': len(pieces),
        'replays': exact.replays,
        'cached_shapes': len(exact.shapes),
        'cache_hits': exact.hits,
    }


def _per_demand(snapshot, plan, chain, start):
    graph = Topology(snapshot)
    orders = list(plan['orders'])
    for index, step in enumerate(chain['steps']):
        begin = start + step['offset']
        orders.append({'id': f"candidate-{index + 1}", 'name': f"候选步骤 {index + 1}",
                       'span': step['span'], 'cap': step['cap'],
                       'start': begin, 'end': begin + step['minutes']})
    bindings = {row['demand']: row['path'] for row in plan['bindings']}
    marks = sorted({plan['window']['start'], plan['window']['end']}
                   | {value for row in snapshot['demands'] + plan['orders'] + orders
                      for value in (row['start'], row['end'])
                      if plan['window']['start'] < value < plan['window']['end']})
    gold = rerouted = blocked = 0
    reroute_by = {}
    block_by = {}
    windows = []
    for begin, end in pairwise(marks):
        baseline = run_slice(graph, snapshot, (), {}, begin, end)
        outcome = run_slice(graph, snapshot, orders, bindings, begin, end)
        duration = end - begin
        before = {ticket['id']: ticket for ticket in baseline['tickets']}
        changes = []
        for ticket in outcome['tickets']:
            old = before[ticket['id']]
            if old['status'] == 'routed' and ticket['status'] == 'blocked':
                blocked += duration
                block_by[ticket['id']] = block_by.get(ticket['id'], 0) + duration
                if ticket['tier'] == 'gold':
                    gold += duration
                changes.append({'id': ticket['id'], 'kind': 'blocked', 'before': old['path'],
                                'after': [], 'reason': ticket.get('reason')})
            elif old['status'] == 'routed' and ticket['status'] == 'routed' and old['path'] != ticket['path']:
                rerouted += duration
                reroute_by[ticket['id']] = reroute_by.get(ticket['id'], 0) + duration
                changes.append({'id': ticket['id'], 'kind': 'rerouted',
                                'before': old['path'], 'after': ticket['path']})
        if changes:
            windows.append({'start': begin, 'end': end, 'changes': changes})
    return {'start': start, 'gold': gold, 'rerouted': rerouted, 'blocked': blocked,
            'reroute_by': reroute_by, 'block_by': block_by, 'windows': windows,
            'start_events': [event for event in _events(snapshot, plan, chain, start)
                             if event['minute'] == start],
            'crossings': crossings(snapshot, plan, chain, start)}


def explain(snapshot, plan, chain, starts):
    """Exact per-minute accounting for each start under discussion."""
    return [_per_demand(snapshot, plan, chain, start) for start in starts]


def crossings(snapshot, plan, chain, start):
    """Business start minutes strictly inside a step's interval at this chain start."""
    hits = []
    for index, step in enumerate(chain['steps']):
        begin = start + step['offset']
        end = begin + step['minutes']
        for demand in snapshot['demands']:
            if begin < demand['start'] < end:
                hits.append({'step': index + 1, 'object': demand['id'],
                             'minute': demand['start'], 'span': step['span'],
                             'from': begin, 'to': end})
    return hits


def _events(snapshot, plan, chain, start):
    """Boundaries that a step edge meets at this start; empty if the start is quiet."""
    catalog = {}
    for demand in snapshot['demands']:
        catalog.setdefault(demand['start'], []).append(('demand-start', demand['id']))
        catalog.setdefault(demand['end'], []).append(('demand-end', demand['id']))
    for order in plan['orders']:
        catalog.setdefault(order['start'], []).append(('order-start', order['id']))
        catalog.setdefault(order['end'], []).append(('order-end', order['id']))
    hits = []
    for index, step in enumerate(chain['steps']):
        for edge, offset in (('start', step['offset']), ('end', step['offset'] + step['minutes'])):
            for kind, ident in catalog.get(start + offset, ()):
                hits.append({'step': index + 1, 'edge': edge, 'kind': kind,
                             'object': ident, 'minute': start + offset})
    for kind, ident in catalog.get(start, ()):
        hits.append({'step': 0, 'edge': 'chain', 'kind': kind, 'object': ident, 'minute': start})
    return hits


def neighbours(snapshot, plan, chain, row):
    """The minutes just before and after a chosen start, with why they lose."""
    exact = Exact(snapshot, plan)
    low, high = chain['range']['start'], chain['range']['end']
    output = []
    for start in (row['start'] - 1, row['start'] + 1):
        if not low <= start <= high:
            continue
        measured = exact.measure(chain, start)
        events = _events(snapshot, plan, chain, start)
        output.append({**measured,
                       'delta_gold': measured['gold'] - row['gold'],
                       'delta_rerouted': measured['rerouted'] - row['rerouted'],
                       'delta_blocked': measured['blocked'] - row['blocked'],
                       'start_events': [event for event in events if event['minute'] == start],
                       'events': events,
                       'crossings': crossings(snapshot, plan, chain, start)})
    return output
