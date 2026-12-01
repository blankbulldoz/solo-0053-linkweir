from collections import Counter


def summarize(slices):
    status_minutes = Counter()
    blocked_by_tier = Counter()
    changed = Counter()
    peak = {}
    split_routed = 0
    split_blocked = 0
    for row in slices:
        after = row['rehearsal']
        duration = row['end'] - row['start']
        for ticket in after['tickets']:
            status_minutes[ticket['status']] += duration
            if ticket['status'] == 'blocked':
                blocked_by_tier[ticket['tier']] += duration
            if ticket.get('kind') == 'split':
                if ticket['status'] == 'routed':
                    split_routed += duration
                else:
                    split_blocked += duration
        for change in row['changes']:
            changed[change['kind']] += duration
        for ident, edge in after['links'].items():
            peak[ident] = max(peak.get(ident, 0), edge['used'])
    return {'minutes': dict(status_minutes), 'blocked_by_tier': dict(blocked_by_tier),
            'changes': dict(changed), 'peak_used': peak,
            'split_minutes': {'routed': split_routed, 'blocked': split_blocked}}
