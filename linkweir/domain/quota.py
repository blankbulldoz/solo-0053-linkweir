from .interval import MAX_MINUTE
from .validation import InputError, code, entries, integer, record, reference, text, unique

MAX_GROUPS = 16
MAX_MEMBERS = 80
MAX_QUOTA_MINUTES = MAX_MINUTE * MAX_MEMBERS


def read_quota(value, demands):
    """Normalize a quota policy.

    A policy holds several duty groups.  Each member demand carries the
    longest continuous block that group tolerates; each group carries one
    total blocked demand-minute allowance.  The same demand may belong to
    more than one group, with a different continuous limit in each.
    """
    row = record(value, '额度策略')
    groups = []
    for item in entries(row.get('groups'), '用户组', MAX_GROUPS):
        record(item, '用户组')
        ident = code(item.get('id'), '用户组 ID')
        members = []
        for entry in entries(item.get('members'), '组成员', MAX_MEMBERS):
            record(entry, '组成员')
            members.append({
                'demand': reference(entry.get('demand'), '组成员需求', demands),
                'continuous': integer(entry.get('continuous'), '最长连续阻断', 0, MAX_MINUTE),
            })
        if not members:
            raise InputError(f"用户组 {ident} 至少需要一项业务")
        if len(members) != len({member['demand'] for member in members}):
            raise InputError(f"用户组 {ident} 不能重复包含同一需求")
        groups.append({
            'id': ident,
            'name': text(item.get('name', ident), '用户组名称'),
            'total': integer(item.get('total'), '全组需求分钟', 0, MAX_QUOTA_MINUTES),
            'members': sorted(members, key=lambda member: member['demand']),
        })
    unique(groups, '用户组')
    if not groups:
        raise InputError('额度策略至少需要一个用户组')
    return sorted(groups, key=lambda group: group['id'])
