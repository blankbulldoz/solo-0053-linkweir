def compare_snapshots(left, right):
    result = {}
    for field in ('sites', 'spans', 'demands'):
        old = {item['id']: item for item in left[field]}
        new = {item['id']: item for item in right[field]}
        updates = []
        for ident in sorted(old.keys() & new.keys()):
            changed = [key for key in old[ident] if old[ident][key] != new[ident][key]]
            if changed:
                replaced = field in ('spans', 'demands') and bool({'source', 'target'}.intersection(changed))
                updates.append({'id': ident, 'state': 'replaced' if replaced else 'modified', 'fields': changed})
        result[field] = {
            'added': sorted(new.keys() - old.keys()), 'removed': sorted(old.keys() - new.keys()),
            'changed': updates,
        }
    return result
