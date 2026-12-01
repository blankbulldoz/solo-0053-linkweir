from .interval import interval
from .validation import InputError, code, entries, integer, record, reference, text, unique

PAIR_TIERS = ('gold', 'silver', 'bulk')


def pair_order(demand):
    return PAIR_TIERS.index(demand['tier']), demand['id']


def read_pair_demands(value, sites, corridors):
    """收发成对业务：去向与回程各有独立速率（Mbps）与时延上限（毫秒）。"""
    corridor_by_endpoints = {}
    for corridor in corridors:
        corridor_by_endpoints.setdefault((corridor['source'], corridor['target']), []).append(corridor['id'])
    demands = []
    for row in entries(value, '成对需求', 80):
        record(row, '成对需求')
        ident = code(row.get('id'), '成对需求 ID')
        source = reference(row.get('source'), '成对需求源站', sites)
        target = reference(row.get('target'), '成对需求目的站', sites)
        tier = row.get('tier')
        if source == target or tier not in PAIR_TIERS:
            raise InputError(f'成对需求 {ident} 需要不同的站点和有效的业务等级')
        if not corridor_by_endpoints.get((source, target)):
            raise InputError(f'成对需求 {ident} 在 {source} 与 {target} 之间没有可用通路组')
        demands.append({
            'id': ident, 'name': text(row.get('name', ident), '成对需求名称'),
            'source': source, 'target': target, 'tier': tier,
            'out_rate': integer(row.get('out_rate'), '去向速率', 1, 100_000),
            'back_rate': integer(row.get('back_rate'), '回程速率', 1, 100_000),
            'out_limit': integer(row.get('out_limit'), '去向时延上限', 1, 60_000),
            'back_limit': integer(row.get('back_limit'), '回程时延上限', 1, 60_000),
            **interval(row, f'成对需求 {ident}'),
        })
    unique(demands, '成对需求')
    return sorted(demands, key=pair_order)


def read_corridor_bindings(value, pair_demands, corridors):
    """为成对需求指定固定通路组；结构合法但容量或时延不足时仍可能被整对阻断。"""
    pairs = {demand['id']: demand for demand in pair_demands}
    groups = {corridor['id']: corridor for corridor in corridors}
    bindings = []
    for row in entries(value, '固定通路组', 48):
        record(row, '固定通路组')
        demand = reference(row.get('demand'), '固定通路组需求', pairs)
        corridor = reference(row.get('corridor'), '固定通路组', groups)
        group = groups[corridor]
        demand_row = pairs[demand]
        if group['source'] != demand_row['source'] or group['target'] != demand_row['target']:
            raise InputError(f'固定通路组 {corridor} 不衔接成对需求 {demand} 的收发站点')
        bindings.append({'demand': demand, 'corridor': corridor})
    demands_bound = [item['demand'] for item in bindings]
    if len(set(demands_bound)) != len(demands_bound):
        raise InputError('同一成对需求只能指定一个固定通路组')
    return sorted(bindings, key=lambda item: item['demand'])
