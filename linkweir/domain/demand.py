from .interval import interval
from .validation import InputError, code, entries, integer, record, reference, text, unique

TIERS = ('gold', 'silver', 'bulk')
SPLIT_POLICIES = ('balance', 'reserve')


def demand_order(demand):
    return TIERS.index(demand['tier']), demand['id']


def read_split_policy(value, ident, spans):
    row = record(value, '分路策略')
    policy = row.get('policy')
    if policy not in SPLIT_POLICIES:
        raise InputError(f"需求 {ident} 的分路策略必须是 {SPLIT_POLICIES[0]} 或 {SPLIT_POLICIES[1]}")
    reserve_span = None
    if policy == 'reserve':
        if 'reserve_span' not in row:
            raise InputError(f"需求 {ident} 的保留余量策略需要指定 reserve_span")
        reserve_span = reference(row.get('reserve_span'), '余量保留线路', spans)
    return {'policy': policy, 'reserve_span': reserve_span}


def read_demands(value, sites, spans=None):
    span_ids = {span['id'] for span in spans} if spans is not None else set()
    demands = []
    for row in entries(value, '需求', 80):
        record(row, '需求')
        ident = code(row.get('id'), '需求 ID')
        source = reference(row.get('source'), '需求源站', sites)
        target = reference(row.get('target'), '需求目的站', sites)
        tier = row.get('tier')
        if source == target or tier not in TIERS:
            raise InputError(f"需求 {ident} 需要不同的站点和有效的业务等级")
        rate = integer(row.get('rate'), '需求速率', 1, 100_000)
        demand = {
            'id': ident, 'name': text(row.get('name', ident), '需求名称'),
            'source': source, 'target': target, 'tier': tier,
            'rate': rate, 'limit': integer(row.get('limit'), '时延上限', 1, 60_000),
            **interval(row, f'需求 {ident}'),
        }
        split = row.get('split')
        if split is None and row.get('kind') == 'split':
            # 接受已规范化的双路径字段，保证档案复算可往返
            split = {'min_slice': row.get('min_slice'), 'policy': row.get('split_policy')}
        if split is not None:
            if rate < 2:
                raise InputError(f"需求 {ident} 的双路径总速率至少为 2 Mbps")
            record(split, '双路径承载申请')
            floor = integer(split.get('min_slice'), '每片下限', 1, rate // 2)
            if floor * 2 > rate:
                raise InputError(f"需求 {ident} 的两片下限之和不能超过总速率")
            policy = read_split_policy(split.get('policy', {'policy': 'balance'}), ident, span_ids)
            demand.update(kind='split', min_slice=floor, split_policy=policy)
        else:
            demand['kind'] = 'single'
        demands.append(demand)
    unique(demands, '需求')
    return sorted(demands, key=demand_order)
