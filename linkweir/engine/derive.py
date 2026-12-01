"""Derive approval-edge plans from the shipped sample manoeuvre.

Choosing the split order and minute is not hard-coded.  Each order of the
sample plan is replayed on its own, the one that blocks the most demand
minutes is selected, and its interval is split at the midpoint.  The first
derived plan ends the first half and starts the second in the same half-open
minute boundary; the second derived plan leaves exactly one minute unblocked
between them.
"""

from .simulation import simulate


def contribution(snapshot, plan):
    """Blocked demand-minutes caused by each single order, worst first."""
    rows = []
    for order in plan['orders']:
        single = {'name': order['id'], 'window': plan['window'],
                  'orders': [order], 'bindings': plan['bindings']}
        result = simulate(snapshot, single)
        rows.append({'id': order['id'],
                     'blocked': result['summary']['minutes'].get('blocked', 0),
                     'duration': order['end'] - order['start']})
    return sorted(rows, key=lambda row: (-row['blocked'], -row['duration'], row['id']))


def derive(snapshot, plan):
    """Return the two derived plans and the replay basis for the split."""
    ranked = contribution(snapshot, plan)
    if not ranked:
        raise ValueError('草案没有可派生的作业')
    chosen = next((row for row in ranked if row['blocked'] > 0), ranked[0])
    order = next(row for row in plan['orders'] if row['id'] == chosen['id'])
    if order['end'] - order['start'] < 2:
        raise ValueError('用于派生的作业至少需要两分钟')
    minute = order['start'] + (order['end'] - order['start']) // 2
    minute = min(max(minute, order['start'] + 1), order['end'] - 1)
    first = {**order, 'id': f"{order['id']}-a", 'name': f"{order['name']}（前段）", 'end': minute}
    second = {**order, 'id': f"{order['id']}-b", 'name': f"{order['name']}（后段）",
              'start': minute, 'end': order['end']}
    after = {**second, 'start': minute + 1}

    def replace(pair):
        rows = []
        for row in plan['orders']:
            rows.extend(pair if row['id'] == order['id'] else [row])
        return sorted(rows, key=lambda row: (row['start'], row['end'], row['id']))

    return {
        'plans': {'handover': {**plan, 'name': '沿岸交接（同一分钟结束并开始）', 'orders': replace([first, second])},
                  'blink': {**plan, 'name': '沿岸只恢复一分钟', 'orders': replace([first, after])}},
        'basis': {'order': order['id'], 'minute': minute,
                  'window': [order['start'], order['end']],
                  'ranked': ranked, 'blocked': chosen['blocked']},
    }
