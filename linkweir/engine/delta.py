def ticket_changes(base, rehearsal):
    changes = []
    before_rows = {ticket['id']: ticket for ticket in base['tickets']}
    after_rows = {ticket['id']: ticket for ticket in rehearsal['tickets']}
    for ident in sorted(before_rows.keys() | after_rows.keys()):
        before = before_rows.get(ident)
        after = after_rows.get(ident)
        if before is None:
            changes.append({'id': ident, 'kind': 'joined', 'before': [], 'after': list(after['path'])})
            continue
        if after is None:
            changes.append({'id': ident, 'kind': 'left', 'before': list(before['path']), 'after': []})
            continue
        if before['status'] != after['status']:
            kind = 'lost' if after['status'] == 'blocked' else 'restored'
        elif before['path'] != after['path']:
            kind = 'rerouted'
        elif before.get('reason') != after.get('reason') or before.get('limiters') != after.get('limiters'):
            kind = 'changed_blocker'
        else:
            continue
        changes.append({'id': ident, 'kind': kind, 'before': before['path'], 'after': after['path']})
    return changes
