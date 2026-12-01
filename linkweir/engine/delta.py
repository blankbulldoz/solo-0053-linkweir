def ticket_changes(base, rehearsal):
    changes = []
    for before, after in zip(base['tickets'], rehearsal['tickets'], strict=True):
        after_leases = after.get('leases', [])
        if before['status'] != after['status']:
            kind = 'lost' if after['status'] == 'blocked' else 'restored'
        elif before['path'] != after['path']:
            # 基线不含租线，因此排练票首次挂上租线即可识别为租用改道。
            kind = 'leased' if after_leases else 'rerouted'
        elif before.get('reason') != after.get('reason') or before.get('limiters') != after.get('limiters'):
            kind = 'changed_blocker'
        else:
            continue
        changes.append({'id': before['id'], 'kind': kind, 'before': before['path'],
                        'after': after['path'], 'leases': after_leases})
    return changes
