def ticket_changes(base, rehearsal):
    changes = []
    for before, after in zip(base['tickets'], rehearsal['tickets'], strict=True):
        if before['status'] != after['status']:
            kind = 'lost' if after['status'] == 'blocked' else 'restored'
        elif before['path'] != after['path']:
            kind = 'rerouted'
        elif before.get('reason') != after.get('reason') or before.get('limiters') != after.get('limiters'):
            kind = 'changed_blocker'
        else:
            continue
        changes.append({'id': before['id'], 'kind': kind, 'before': before['path'], 'after': after['path']})
    return changes
