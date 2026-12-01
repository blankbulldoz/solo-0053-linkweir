from .demand import TIERS
from .interval import interval
from .validation import InputError, code, entries, integer, record, reference, text, unique

PROFILE_LIMIT = 2
LADDER_LIMIT = 40
ADDITION_LIMIT = 40
POINT_LIMIT = 480
TOTAL_POINT_LIMIT = 800


def read_points(value, label, bounds):
    rows = entries(value, label, POINT_LIMIT)
    if not rows:
        raise InputError(f'{label} 至少需要一个增长点')
    points = []
    for row in rows:
        record(row, label)
        points.append({
            'at': integer(row.get('at'), '增长时刻', bounds[0], bounds[1]),
            'rate': integer(row.get('rate'), '增长速率', 1, 100_000),
        })
    moments = {point['at'] for point in points}
    if len(moments) != len(points):
        raise InputError(f'{label} 的增长时刻不能重复')
    return sorted(points, key=lambda point: point['at'])


def read_ladders(value, sites, bounds):
    ladders = []
    matches = set()
    for row in entries(value, '增长阶梯', LADDER_LIMIT):
        record(row, '增长阶梯')
        ident = code(row.get('id'), '阶梯 ID')
        tier = row.get('tier')
        if tier not in TIERS:
            raise InputError(f'增长阶梯 {ident} 需要有效的业务等级')
        site = reference(row.get('site'), '阶梯源站', sites)
        if (tier, site) in matches:
            raise InputError(f'同一曲线内等级与源站组合不能重复：{tier} / {site}')
        matches.add((tier, site))
        ladders.append({
            'id': ident, 'request': text(row.get('request'), '原始请求标识'),
            'tier': tier, 'site': site,
            'points': read_points(row.get('points'), f'阶梯 {ident} 的增长点', bounds),
        })
    unique(ladders, '增长阶梯')
    return sorted(ladders, key=lambda row: (row['tier'], row['site'], row['id']))


def read_additions(value, snapshot, bounds):
    existing = {demand['id'] for demand in snapshot['demands']}
    additions = []
    for row in entries(value, '新增业务', ADDITION_LIMIT):
        record(row, '新增业务')
        ident = code(row.get('id'), '新增业务 ID')
        if ident in existing:
            raise InputError(f'新增业务 {ident} 与拓扑内需求 ID 冲突')
        source = reference(row.get('source'), '新增业务源站', {site['id'] for site in snapshot['sites']})
        target = reference(row.get('target'), '新增业务目的站', {site['id'] for site in snapshot['sites']})
        tier = row.get('tier')
        if source == target or tier not in TIERS:
            raise InputError(f"新增业务 {ident} 需要不同的站点和有效的业务等级")
        addition = {
            'id': ident, 'name': text(row.get('name', ident), '新增业务名称'),
            'request': text(row.get('request'), '原始请求标识'),
            'source': source, 'target': target, 'tier': tier,
            'rate': integer(row.get('rate'), '新增业务速率', 1, 100_000),
            'limit': integer(row.get('limit'), '新增业务时延上限', 1, 60_000),
            **interval(row, f'新增业务 {ident}', bounds),
        }
        points = row.get('points', [])
        addition['points'] = read_points(points, f'新增业务 {ident} 的增长点', bounds) if points else []
        additions.append(addition)
    unique(additions, '新增业务')
    return sorted(additions, key=lambda row: (TIERS.index(row['tier']), row['id']))


def read_profiles(value, snapshot, window):
    profiles = []
    bounds = (window['start'], window['end'] - 1)
    for row in entries(value, '增长曲线', PROFILE_LIMIT):
        record(row, '增长曲线')
        ident = code(row.get('id'), '增长曲线 ID')
        profile = {
            'id': ident, 'name': text(row.get('name', ident), '增长曲线名称'),
            'ladders': read_ladders(row.get('ladders', []), {s['id'] for s in snapshot['sites']}, bounds),
            'additions': read_additions(row.get('additions', []), snapshot, bounds),
        }
        total = sum(len(ladder['points']) for ladder in profile['ladders'])
        total += sum(len(addition['points']) for addition in profile['additions'])
        if total > TOTAL_POINT_LIMIT:
            raise InputError(f'增长曲线 {ident} 的增长点总数不能超过 {TOTAL_POINT_LIMIT}')
        profiles.append(profile)
    unique(profiles, '增长曲线')
    return sorted(profiles, key=lambda profile: profile['id'])
