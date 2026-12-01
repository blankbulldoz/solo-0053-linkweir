from collections import Counter, defaultdict


def _merge_intervals(spans):
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [{'start': start, 'end': end} for start, end in merged]


def lease_dependencies(results):
    # 票 -> 租线 -> 连续承载区间（逐段合并相邻时片，便于值班员逐段回查）。
    raw = defaultdict(list)
    for row in results:
        for ticket in row['rehearsal']['tickets']:
            for lease in ticket.get('leases', ()):
                raw[(ticket['id'], lease)].append([row['start'], row['end']])
    grouped = defaultdict(list)
    for (ticket_id, lease), spans in raw.items():
        grouped[ticket_id].append({'lease': lease, 'intervals': _merge_intervals(spans)})
    return {ticket_id: sorted(entries, key=lambda item: item['lease'])
            for ticket_id, entries in sorted(grouped.items())}


def lease_windows(leases):
    return [{'lease': lease['id'], 'start': lease['start'], 'end': lease['end'],
             'source': lease['source'], 'target': lease['target'],
             'capacity': lease['capacity'], 'delay': lease['delay']}
            for lease in leases]


def summarize(results, leases=()):
    status_minutes = Counter()
    blocked_by_tier = Counter()
    changed = Counter()
    peak = {}
    leased_minutes = Counter()
    for row in results:
        after = row['rehearsal']
        duration = row['end'] - row['start']
        for ticket in after['tickets']:
            status_minutes[ticket['status']] += duration
            if ticket['status'] == 'blocked':
                blocked_by_tier[ticket['tier']] += duration
            for lease in ticket.get('leases', ()):
                leased_minutes[lease] += duration
        for change in row['changes']:
            changed[change['kind']] += duration
        for ident, edge in after['links'].items():
            peak[ident] = max(peak.get(ident, 0), edge['used'])
    return {'minutes': dict(status_minutes), 'blocked_by_tier': dict(blocked_by_tier),
            'changes': dict(changed), 'peak_used': peak,
            'leased_minutes': dict(leased_minutes),
            'lease_windows': lease_windows(leases),
            'lease_dependencies': lease_dependencies(results)}
