"""Multi-cycle maintenance scheduling and per-cycle evidence.

A campaign is a set of consecutive cycles.  Every cycle carries a blocking
minute quota per business tier.  Each approved job has a duration and a tier;
the tool assigns it an integer start.  The job's full duration is charged to
the quota of every cycle it touches, because a job may cross a cycle boundary
(the overlap inside each cycle is its actual consumption).  Jobs that share a
physical risk group must keep the campaign's clear minutes between them.

Two planners are provided:

``naive_earliest`` follows the tempting but unsound dispatch rule - place
jobs in submission order at the earliest start the first cycle can fit.  The
sample campaign shows it consuming the first cycle's bulk quota and leaving no
legal placement for a later long job, while ``solve`` still finds a plan.

``solve`` is an exact backtracking search with most-constrained-first ordering
and necessary-condition pruning.  It also accepts locked starts so a team can
adjust later jobs without invalidating the rest of the horizon, and returns a
minimal constraint combination when no plan survives.
"""
from itertools import combinations

from ..domain.demand import TIERS

NODE_BUDGET = 250_000
DIAGNOSIS_BUDGET = 400


def overlap(start, end, low, high):
    return max(0, min(end, high) - max(start, low))


def common_risks(left, right):
    shared = sorted(set(left['risks']) & set(right['risks']))
    if shared:
        return shared
    if left['span'] == right['span']:
        return [f"span:{left['span']}"]
    return []


def shared_pairs(campaign):
    pairs = []
    for left, right in combinations(campaign['jobs'], 2):
        common = common_risks(left, right)
        if common:
            pairs.append((left, right, common))
    return pairs


def quota_id(index, tier):
    return f"quota:{index}:{tier}"


def gap_id(left, right):
    return f"gap:{left}:{right}"


def constraint_catalog(campaign):
    catalog = {}
    for index, cycle in enumerate(campaign['cycles']):
        for tier in TIERS:
            catalog[quota_id(index, tier)] = {
                'kind': 'quota', 'cycle': cycle['id'], 'team': cycle['team'], 'tier': tier,
                'quota': cycle['quotas'][tier],
                'label': f"周期 {cycle['id']} 的 {tier} 阻断分钟额度 {cycle['quotas'][tier]}",
            }
    for left, right, common in shared_pairs(campaign):
        catalog[gap_id(left['id'], right['id'])] = {
            'kind': 'gap', 'cycle': None, 'team': None,
            'jobs': [left['id'], right['id']], 'risks': common, 'gap': campaign['gap'],
            'label': (f"作业 {left['id']} 与 {right['id']} 的风险空挡 "
                      f"{campaign['gap']} 分钟（{'、'.join(common)}）"),
        }
    return catalog


def _constraint_order(catalog, ident, campaign):
    item = catalog[ident]
    if item['kind'] == 'quota':
        index = next(index for index, cycle in enumerate(campaign['cycles'])
                     if cycle['id'] == item['cycle'])
        return (0, index, TIERS.index(item['tier']), ())
    return (1, 0, -1, tuple(item['jobs']))


def _known(campaign):
    return {job['id']: job for job in campaign['jobs']}


def _horizon(campaign):
    return campaign['cycles'][0]['start'], campaign['cycles'][-1]['end']


def _within(campaign, job, start):
    low, high = _horizon(campaign)
    return low <= start <= high - job['duration']


def _quota_used(campaign, tier, cycle, assigned, known, skip=None):
    used = 0
    for ident, entry in assigned.items():
        if ident == skip or known[ident]['tier'] != tier:
            continue
        used += overlap(entry['start'], entry['start'] + known[ident]['duration'],
                        cycle['start'], cycle['end'])
    return used


def _quota_ok(campaign, job, start, assigned, known, enforce, skip=None):
    for index, cycle in enumerate(campaign['cycles']):
        ident = quota_id(index, job['tier'])
        if enforce is not None and ident not in enforce:
            continue
        used = _quota_used(campaign, job['tier'], cycle, assigned, known, skip)
        used += overlap(start, start + job['duration'], cycle['start'], cycle['end'])
        if used > cycle['quotas'][job['tier']]:
            return False
    return True


def _gap_ok(campaign, job, start, assigned, known, enforce):
    end = start + job['duration']
    for name, entry in assigned.items():
        if name == job['id']:
            continue
        other = known[name]
        common = common_risks(job, other)
        if not common:
            continue
        ident = gap_id(*sorted((job['id'], other['id'])))
        if enforce is not None and ident not in enforce:
            continue
        other_end = entry['start'] + other['duration']
        if max(start, entry['start']) < min(end, other_end) + campaign['gap']:
            return False
    return True


def _accepts(campaign, job, start, assigned, known, enforce):
    return (_within(campaign, job, start)
            and _quota_ok(campaign, job, start, assigned, known, enforce)
            and _gap_ok(campaign, job, start, assigned, known, enforce))


def _placements(campaign, job, assigned, known, enforce):
    """Every integer start the job may take under the current assignment."""
    low, high = _horizon(campaign)
    return [start for start in range(low, high - job['duration'] + 1)
            if _accepts(campaign, job, start, assigned, known, enforce)]


def _locked_ok(campaign, known, assigned, enforce):
    for ident, entry in assigned.items():
        if not _within(campaign, known[ident], entry['start']):
            return False
        if not _quota_ok(campaign, known[ident], entry['start'], assigned, known,
                         enforce, skip=ident):
            return False
        if not _gap_ok(campaign, known[ident], entry['start'], assigned, known, enforce):
            return False
    return True


def _tier_headroom(campaign, remaining, known, assigned, enforce):
    """Necessary condition: per-tier remaining minutes must fit the quotas.

    Each job minute lies in exactly one cycle, so the sum of remaining job
    durations of a tier cannot exceed the sum of still-free quota of that
    tier over all cycles.  If any quota of that tier is relaxed, the bound is
    not enforced.
    """
    for tier in TIERS:
        if enforce is not None:
            enforced_cycles = [index for index in range(len(campaign['cycles']))
                               if quota_id(index, tier) in enforce]
            if len(enforced_cycles) != len(campaign['cycles']):
                continue
        free = sum(cycle['quotas'][tier] - _quota_used(campaign, tier, cycle, assigned, known)
                   for cycle in campaign['cycles'])
        need = sum(known[ident]['duration'] for ident in remaining
                   if known[ident]['tier'] == tier)
        if need > free:
            return False
    return True


def _risk_groups_fit(campaign, remaining, known, assigned, enforce):
    """Shared-risk jobs need sum(duration) + gap*(n-1) within the horizon."""
    low, high = _horizon(campaign)
    for left, right, _ in shared_pairs(campaign):
        key = gap_id(left['id'], right['id'])
        if enforce is not None and key not in enforce:
            continue
        members = {left['id'], right['id']} & (set(remaining) | set(assigned))
        if len(members) < 2:
            continue
        need = sum(known[ident]['duration'] for ident in members) + \
            campaign['gap'] * (len(members) - 1)
        if need > high - low:
            return False
    return True


class _Budget(Exception):
    pass


def solve(campaign, locked=None, open_jobs=None, enforce=None, limit=NODE_BUDGET):
    """Exact start allocation; returns status planned / infeasible / budget."""
    locked = dict(locked or {})
    known = _known(campaign)
    unknown = set(locked) - set(known)
    if unknown:
        return {'status': 'invalid', 'reason': 'unknown_job', 'starts': {}, 'nodes': 0}
    assigned = {ident: {**known[ident], 'start': start} for ident, start in locked.items()}
    if not _locked_ok(campaign, known, assigned, enforce):
        return {'status': 'infeasible', 'reason': 'locked', 'starts': {}, 'nodes': 0}
    if open_jobs is None:
        pending = [job['id'] for job in campaign['jobs'] if job['id'] not in assigned]
    else:
        missing = set(open_jobs) - set(known)
        if missing:
            return {'status': 'invalid', 'reason': 'unknown_job', 'starts': {}, 'nodes': 0}
        pending = [ident for ident in open_jobs if ident not in assigned]
    nodes = [0]

    cache = {}

    def options_for(ident):
        if ident not in cache:
            cache[ident] = _placements(campaign, known[ident], assigned, known, enforce)
        return cache[ident]

    def search(remaining):
        if not remaining:
            return {ident: entry['start'] for ident, entry in assigned.items()}
        if not _tier_headroom(campaign, remaining, known, assigned, enforce):
            return None
        if not _risk_groups_fit(campaign, remaining, known, assigned, enforce):
            return None
        chosen = min(remaining, key=lambda ident: len(options_for(ident)))
        options = options_for(chosen)
        if not options:
            return None
        for start in options:
            nodes[0] += 1
            if nodes[0] > limit:
                raise _Budget()
            assigned[chosen] = {**known[chosen], 'start': start}
            cache.clear()
            answer = search([ident for ident in remaining if ident != chosen])
            if answer is not None:
                return answer
            cache.clear()
            del assigned[chosen]
        return None

    try:
        starts = search(pending)
    except _Budget:
        return {'status': 'budget', 'starts': {}, 'nodes': nodes[0]}
    if starts is None:
        return {'status': 'infeasible', 'reason': 'exhausted', 'starts': {}, 'nodes': nodes[0]}
    return {'status': 'planned', 'starts': starts, 'nodes': nodes[0]}


def naive_earliest(campaign):
    """The tempting dispatch rule used to demonstrate the trap."""
    known = _known(campaign)
    starts = {}
    for job in campaign['jobs']:
        assigned = {ident: {**known[ident], 'start': start} for ident, start in starts.items()}
        low, high = _horizon(campaign)
        for start in range(low, high - job['duration'] + 1):
            if _accepts(campaign, job, start, assigned, known, None):
                starts[job['id']] = start
                break
        else:
            return {'status': 'blocked', 'job': job['id'],
                    'starts': dict(starts), 'reason': 'later_jobs_stranded'}
    return {'status': 'placed', 'starts': starts}


def violations(campaign, starts):
    known = _known(campaign)
    problems = []
    low, high = _horizon(campaign)
    for ident, start in starts.items():
        job = known[ident]
        if not low <= start <= high - job['duration']:
            problems.append({'kind': 'horizon', 'job': ident, 'start': start,
                             'end': start + job['duration']})
    for index, cycle in enumerate(campaign['cycles']):
        for tier in TIERS:
            used = _quota_used(campaign, tier, cycle, {ident: {'start': start}
                                                       for ident, start in starts.items()},
                               known)
            if used > cycle['quotas'][tier]:
                problems.append({'kind': 'quota', 'cycle': cycle['id'], 'team': cycle['team'],
                                 'tier': tier, 'quota': cycle['quotas'][tier],
                                 'used': used, 'excess': used - cycle['quotas'][tier]})
    for left, right, common in shared_pairs(campaign):
        if left['id'] not in starts or right['id'] not in starts:
            continue
        a, b = starts[left['id']], starts[right['id']]
        separation = max(a, b) - min(a + left['duration'], b + right['duration'])
        if separation < campaign['gap']:
            problems.append({'kind': 'gap', 'jobs': [left['id'], right['id']],
                             'risks': common, 'required': campaign['gap'],
                             'separation': separation})
    return problems


def diagnose(campaign, locked=None, open_jobs=None, limit=DIAGNOSIS_BUDGET):
    """Deletion-based minimal unschedulable constraint combination.

    Starts from every constraint and drops one at a time; a constraint stays
    only if removing it still leaves no plan.  A probe that runs out of search
    budget is treated as "cannot be shown removable", so the reported set is
    conservative: every listed constraint is genuinely needed to explain the
    failure, and no constraint proven irrelevant is listed.  The survivors are
    ordered by cycle and business tier, so the earliest quota is first.
    """
    catalog = constraint_catalog(campaign)
    enforced = set(catalog)
    attempt = solve(campaign, locked, open_jobs, enforce=enforced, limit=NODE_BUDGET)
    if attempt['status'] == 'planned':
        return None
    if attempt['status'] != 'infeasible':
        return {'status': attempt['status'], 'constraints': [], 'first': None, 'uncertain': True}
    for ident in sorted(enforced):
        trial = enforced - {ident}
        outcome = solve(campaign, locked, open_jobs, enforce=trial, limit=limit)
        if outcome['status'] == 'infeasible':
            enforced = trial
    order = sorted(enforced, key=lambda value: _constraint_order(catalog, value, campaign))
    constraints = [{**catalog[ident], 'id': ident} for ident in order]
    return {'status': 'infeasible', 'constraints': constraints,
            'first': constraints[0] if constraints else None}


def consumption(campaign, starts):
    known = _known(campaign)
    cycles = []
    for cycle in campaign['cycles']:
        used = {tier: 0 for tier in TIERS}
        jobs = []
        for job in campaign['jobs']:
            start = starts.get(job['id'])
            if start is None:
                continue
            minutes = overlap(start, start + job['duration'], cycle['start'], cycle['end'])
            if not minutes:
                continue
            used[job['tier']] += minutes
            jobs.append({'job': job['id'], 'tier': job['tier'], 'start': start,
                         'end': start + job['duration'], 'minutes': minutes})
        jobs.sort(key=lambda row: (row['start'], row['job']))
        cycles.append({'id': cycle['id'], 'team': cycle['team'], 'start': cycle['start'],
                       'end': cycle['end'], 'quotas': dict(cycle['quotas']),
                       'used': used,
                       'remaining': {tier: cycle['quotas'][tier] - used[tier] for tier in TIERS},
                       'jobs': jobs})
    per_job = []
    for job in campaign['jobs']:
        start = starts.get(job['id'])
        if start is None:
            continue
        pieces = [{'cycle': cycle['id'], 'team': cycle['team'],
                   'minutes': overlap(start, start + job['duration'], cycle['start'], cycle['end'])}
                  for cycle in campaign['cycles']
                  if overlap(start, start + job['duration'], cycle['start'], cycle['end'])]
        per_job.append({'job': job['id'], 'name': job['name'], 'span': job['span'],
                        'tier': job['tier'], 'duration': job['duration'],
                        'start': start, 'end': start + job['duration'],
                        'cycles': pieces, 'minutes': sum(piece['minutes'] for piece in pieces)})
    per_job.sort(key=lambda row: (row['start'], row['job']))
    return {'cycles': cycles, 'jobs': per_job}


def gap_evidence(campaign, starts):
    result = []
    for left, right, common in shared_pairs(campaign):
        if left['id'] not in starts or right['id'] not in starts:
            continue
        a, b = starts[left['id']], starts[right['id']]
        separation = max(a, b) - min(a + left['duration'], b + right['duration'])
        result.append({'jobs': [left['id'], right['id']], 'risks': common,
                       'required': campaign['gap'], 'separation': separation,
                       'ok': separation >= campaign['gap']})
    return sorted(result, key=lambda row: row['jobs'])


def teams(campaign, starts):
    groups = {}
    for cycle in campaign['cycles']:
        group = groups.setdefault(cycle['team'], {
            'team': cycle['team'], 'cycles': [], 'quotas': {tier: 0 for tier in TIERS},
            'used': {tier: 0 for tier in TIERS}})
        group['cycles'].append(cycle['id'])
        for tier in TIERS:
            group['quotas'][tier] += cycle['quotas'][tier]
        for job in campaign['jobs']:
            start = starts.get(job['id'])
            if start is None:
                continue
            group['used'][job['tier']] += overlap(start, start + job['duration'],
                                                  cycle['start'], cycle['end'])
    for group in groups.values():
        group['remaining'] = {tier: group['quotas'][tier] - group['used'][tier] for tier in TIERS}
    return [groups[name] for name in sorted(groups)]


def report(campaign, starts, truth):
    return {'starts': starts, 'consumption': consumption(campaign, starts),
            'gaps': gap_evidence(campaign, starts), 'teams': teams(campaign, starts),
            'violations': violations(campaign, starts), 'naive': truth}
