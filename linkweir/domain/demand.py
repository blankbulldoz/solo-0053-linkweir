from .interval import interval
from .validation import InputError, code, entries, integer, record, reference, text, unique

TIERS = ('gold', 'silver', 'bulk')


def demand_order(demand):
    return TIERS.index(demand['tier']), demand['id']


def read_demands(value, sites):
    demands = []
    for row in entries(value, '需求', 80):
        record(row, '需求')
        ident = code(row.get('id'), '需求 ID')
        source = reference(row.get('source'), '需求源站', sites)
        target = reference(row.get('target'), '需求目的站', sites)
        tier = row.get('tier')
        if source == target or tier not in TIERS:
            raise InputError(f"需求 {ident} 需要不同的站点和有效的业务等级")
        demands.append({
            'id': ident, 'name': text(row.get('name', ident), '需求名称'),
            'source': source, 'target': target, 'tier': tier,
            'rate': integer(row.get('rate'), '需求速率', 1, 100_000),
            'limit': integer(row.get('limit'), '时延上限', 1, 60_000),
            **interval(row, f'需求 {ident}'),
        })
    unique(demands, '需求')
    return sorted(demands, key=demand_order)
