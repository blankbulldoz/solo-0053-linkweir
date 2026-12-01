def _route_of(ticket):
    if ticket.get('kind') == 'split' and ticket.get('paths'):
        return [tuple(path) for path in ticket['paths']]
    return [tuple(ticket['path'])]


def _detail_of(ticket):
    return ticket.get('slices'), tuple(ticket.get('limiters', ())), ticket.get('reason')


def ticket_changes(base, rehearsal):
    changes = []
    for before, after in zip(base['tickets'], rehearsal['tickets'], strict=True):
        if before['status'] != after['status']:
            kind = 'lost' if after['status'] == 'blocked' else 'restored'
        elif _route_of(before) != _route_of(after) or before.get('slices') != after.get('slices'):
            kind = 'rerouted'
        elif _detail_of(before) != _detail_of(after):
            kind = 'changed_blocker'
        else:
            continue
        changes.append({'id': before['id'], 'kind': kind,
                        'before': before['path'], 'after': after['path']})
    return changes
