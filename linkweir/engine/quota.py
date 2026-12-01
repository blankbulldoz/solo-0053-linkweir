"""Quota assessment over one finished replay.

The assessment consumes a replay result rather than replaying the network.
Every duty group therefore sees the same minute-by-minute tickets:

* continuity is each demand's longest contiguous blocked run in that replay
  (half-open slice edges merge, a demand joining or leaving the observation
  ends the run), reported even when the review only covers part of it;
* the group total accumulates blocked demand-minutes inside the union of the
  review windows, so one minute is counted once per group no matter how many
  reviews cover it;
* a follow-up review reports only the minutes the earlier reviews did not
  cover, without changing the replay.
"""

from collections import defaultdict

from .. import ASSESS_RULESET


def merge_ranges(ranges):
    """Union half-open intervals; touching ranges merge into one."""
    merged = []
    for start, end in sorted(ranges):
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [[start, end] for start, end in merged]


def subtract_ranges(ranges, removed):
    """Half-open difference, used to report only newly reviewed minutes."""
    remaining = [list(item) for item in ranges]
    for start, end in removed:
        next_round = []
        for low, high in remaining:
            if end <= low or high <= start:
                next_round.append([low, high])
                continue
            if low < start:
                next_round.append([low, start])
            if end < high:
                next_round.append([end, high])
        remaining = next_round
    return remaining


def intersect_ranges(left, right):
    pieces = []
    for start, end in left:
        for low, high in right:
            cut = [max(start, low), min(end, high)]
            if cut[0] < cut[1]:
                pieces.append(cut)
    return merge_ranges(pieces)


def measure(ranges):
    return sum(end - start for start, end in ranges)


def _runs(rows):
    """Contiguous blocked runs from replay rows in time order."""
    merged = []
    for start, end in rows:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def blocked_runs(outcome):
    """Per demand, contiguous blocked runs in the rehearsal replay.

    Slice edges are half-open and contiguous, so touching blocked slices form
    one run.  A demand that joins or leaves the observation has tickets only
    in the slices where it is active; a blocked run cannot bridge that absence
    because the next blocked slice would not touch the previous one.
    """
    runs = defaultdict(list)
    for row in outcome['slices']:
        for ticket in row['rehearsal']['tickets']:
            if ticket['status'] == 'blocked':
                runs[ticket['id']].append([row['start'], row['end']])
    return {demand: _runs(rows) for demand, rows in runs.items()}


def review_union(replay_window, reviews):
    clipped = []
    for review in reviews:
        low = max(replay_window['start'], review['window']['start'])
        high = min(replay_window['end'], review['window']['end'])
        if low < high:
            clipped.append([low, high])
    return merge_ranges(clipped)


def attribute(reviews, ranges):
    """Pair each merged range with the review IDs that cover it."""
    return [{'reviews': sorted(review['id'] for review in reviews
                               if review['window']['start'] < end and start < review['window']['end']),
             'start': start, 'end': end} for start, end in ranges]


def assess_group(outcome, group, reviews, union, prior_union=()):
    """Judge one duty group.

    ``union`` is the merged review coverage and ``prior_union`` the coverage
    an earlier assessment already counted.  Neither alters the replay.
    """
    runs = blocked_runs(outcome)
    earlier = merge_ranges(prior_union) if prior_union else []
    added = subtract_ranges(union, earlier) if earlier else [list(item) for item in union]
    members = []
    violations = []
    counted = 0
    for member in group['members']:
        demand = member['demand']
        whole = runs.get(demand, [])
        inside = intersect_ranges(whole, union)
        longest = max((end - start for start, end in inside), default=0)
        minutes = measure(inside)
        counted += minutes
        if longest > member['continuous']:
            evidence = [dict(row, demand=demand)
                        for row in attribute(reviews, inside)
                        if row['end'] - row['start'] > member['continuous']]
            violations.append({
                'group': group['id'], 'demand': demand, 'kind': 'continuous',
                'limit': member['continuous'], 'value': longest,
                'limit_label': '最长连续阻断 (分钟)',
                'value_label': '复查内最长连续阻断 (分钟)',
                'evidence': evidence,
            })
        members.append({
            'demand': demand, 'continuous': member['continuous'],
            'blocked': [list(run) for run in whole],
            'blocked_minutes': measure(whole),
            'longest_blocked': max((end - start for start, end in whole), default=0),
            'reviewed': [list(piece) for piece in inside],
            'reviewed_minutes': minutes,
            'added': [list(piece) for piece in intersect_ranges(inside, added)],
            'evidence': attribute(reviews, inside),
        })
    if counted > group['total']:
        violations.append({
            'group': group['id'], 'demand': None, 'kind': 'total',
            'limit': group['total'], 'value': counted,
            'limit_label': '全组需求分钟',
            'value_label': '复查并集内阻断需求分钟',
            'evidence': [dict(row, demand=member['demand'])
                         for member in members for row in member['evidence']],
        })
    return {
        'id': group['id'], 'name': group['name'], 'total': group['total'],
        'members': members, 'counted': counted, 'approved': not violations,
        'violations': violations,
    }


def assess(outcome, policy, reviews, prior_union=()):
    """Judge every duty group against the same replay and review union."""
    window = {'start': outcome['slices'][0]['start'], 'end': outcome['slices'][-1]['end']}
    union = review_union(window, reviews)
    earlier = merge_ranges(prior_union) if prior_union else []
    added = subtract_ranges(union, earlier) if earlier else [list(item) for item in union]
    groups = [assess_group(outcome, group, reviews, union, prior_union) for group in policy]
    violations = [violation for group in groups for violation in group['violations']]
    return {
        'ruleset': ASSESS_RULESET,
        'reviews': [{'id': review['id'], **review['window']} for review in reviews],
        'reviewed': union, 'reviewed_minutes': measure(union),
        'carried_minutes': measure(intersect_ranges(union, earlier)),
        'added': added, 'added_minutes': measure(added),
        'groups': groups, 'violations': violations, 'approved': not violations,
    }
