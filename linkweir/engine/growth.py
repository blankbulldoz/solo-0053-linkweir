"""Effective per-minute demand view produced by a growth profile.

Growth rules only change the *rate* of demands that genuinely exist at the
queried minute.  A ladder point outside a demand's half-open life interval can
never bring that demand online, and an addition only exists inside its own
interval, so rules crossing business start/end moments cannot inflate traffic.
"""
from ..domain.demand import demand_order
from ..domain.interval import active


def ladder_index(profile):
    return {(ladder['tier'], ladder['site']): ladder for ladder in profile['ladders']}


def _step(points, minute):
    chosen = None
    for point in points:
        if point['at'] <= minute:
            chosen = point
        else:
            break
    return chosen


def effective_demands(snapshot, profile, minute):
    """Return (active demands with effective rates, origin evidence by id)."""
    ladders = ladder_index(profile)
    demands, origins = [], {}
    for demand in snapshot['demands']:
        if not active(demand, minute):
            continue
        ladder = ladders.get((demand['tier'], demand['source']))
        point = _step(ladder['points'], minute) if ladder else None
        current = dict(demand)
        if point is None:
            origins[demand['id']] = {'kind': 'snapshot', 'rate': demand['rate']}
        else:
            current['rate'] = point['rate']
            origins[demand['id']] = {
                'kind': 'ladder', 'profile': profile['id'], 'rule': ladder['id'],
                'request': ladder['request'], 'at': point['at'],
                'from_rate': demand['rate'], 'to_rate': point['rate'],
            }
        demands.append(current)
    for addition in profile['additions']:
        if not active(addition, minute):
            continue
        point = _step(addition['points'], minute)
        current = {key: addition[key] for key in ('id', 'name', 'source', 'target', 'tier', 'limit')}
        if point is None:
            current['rate'] = addition['rate']
            origins[addition['id']] = {
                'kind': 'addition', 'profile': profile['id'], 'rule': addition['id'],
                'request': addition['request'], 'to_rate': addition['rate'],
            }
        else:
            current['rate'] = point['rate']
            origins[addition['id']] = {
                'kind': 'addition_step', 'profile': profile['id'], 'rule': addition['id'],
                'request': addition['request'], 'at': point['at'],
                'from_rate': addition['rate'], 'to_rate': point['rate'],
            }
        demands.append(current)
    return sorted(demands, key=demand_order), origins


def profile_boundaries(profile):
    """All event minutes that can change the effective demand view."""
    moments = set()
    for ladder in profile['ladders']:
        moments.update(point['at'] for point in ladder['points'])
    for addition in profile['additions']:
        moments.add(addition['start'])
        moments.add(addition['end'])
        moments.update(point['at'] for point in addition['points'])
    return moments
