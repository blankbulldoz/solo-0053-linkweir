"""夜班后台传输编排的输入规约。

输入文档在 Linkweir 既有 ``snapshot``（有向拓扑 + 原先在线需求）与
``online_plan``（观察轴、检修作业、在线需求固定路径）之上，增加一个
``transfer`` 段描述夜班后台传输：总量、最早开跑、最后完成、允许速率档、
最长暂停分钟数与时延预算，以及可选的主用/备用路线候选。

时刻一律为整数分钟、半开区间，与 ``linkweir.domain`` 既有规约一致。
"""
from ..domain.interval import MAX_MINUTE
from ..domain.plan import read_plan
from ..domain.snapshot import read_snapshot
from ..domain.validation import InputError, code, entries, integer, record, text

OBJECTIVES = ('earliest_finish', 'fewest_reconnects')
ROLE_CHOICES = ('primary', 'backup', 'candidate')


def read_route_candidates(value, snapshot, source, target):
    """校验显式路线候选：连续、无回环、从传输源站到目的站。"""
    candidates = []
    seen = set()
    spans = {edge['id']: edge for edge in snapshot['spans']}
    for row in entries(value, '路线候选', 12):
        record(row, '路线候选')
        ident = code(row.get('id'), '路线候选 ID')
        if ident in seen:
            raise InputError(f'路线候选 ID 不能重复：{ident}')
        seen.add(ident)
        role = row.get('role', 'candidate')
        if role not in ROLE_CHOICES:
            raise InputError(f'路线候选 {ident} 的角色必须是 {"/".join(ROLE_CHOICES)}')
        path = [code(item, f'路线候选 {ident} 线路') for item in entries(row.get('path'), '候选路径', 63)]
        if not path:
            raise InputError(f'路线候选 {ident} 至少需要一条线路')
        site = source
        visited = {site}
        for span_id in path:
            edge = spans.get(span_id)
            if edge is None:
                raise InputError(f'路线候选 {ident} 引用了不存在的线路 {span_id}')
            if edge['source'] != site or edge['target'] in visited:
                raise InputError(f'路线候选 {ident} 在 {span_id} 不连续或发生回环')
            site = edge['target']
            visited.add(site)
        if site != target:
            raise InputError(f'路线候选 {ident} 没有从 {source} 到达 {target}')
        candidates.append({'id': ident, 'role': role, 'path': path, 'source': 'declared'})
    return candidates


def read_transfer(row, snapshot, axis):
    row = record(row, '夜班传输')
    sites = {site['id'] for site in snapshot['sites']}
    ident = code(row.get('id', 'night-transfer'), '传输任务 ID')
    source = code(row.get('source'), '传输源站')
    target = code(row.get('target'), '传输目的站')
    if source not in sites or target not in sites:
        raise InputError('传输源站或目的站不存在于拓扑')
    if source == target:
        raise InputError('传输源站与目的站不能相同')

    if 'volume_mb' in row:
        volume_mb = integer(row.get('volume_mb'), '传输总量(MB)', 1, 100_000_000)
        volume_mbit = volume_mb * 8
    elif 'volume_mbit' in row:
        volume_mbit = integer(row.get('volume_mbit'), '传输总量(Mbit)', 1, 800_000_000)
        volume_mb = volume_mbit / 8
    else:
        raise InputError('传输任务需要 volume_mb（或 volume_mbit）给出总量')

    earliest = integer(row.get('earliest_start'), '最早开跑分钟', 0, MAX_MINUTE - 1)
    latest = integer(row.get('latest_finish'), '最后完成分钟', 1, MAX_MINUTE)
    if earliest >= latest:
        raise InputError('最早开跑必须早于最后完成')
    if earliest < axis['start'] or latest > axis['end']:
        raise InputError(
            f'传输时间窗 [{earliest}, {latest}) 必须位于在线观察轴 '
            f'[{axis["start"]}, {axis["end"]}) 内')

    tiers = sorted({integer(tier, '允许速率档(Mbps)', 1, 100_000)
                    for tier in entries(row.get('rate_tiers'), '允许速率档', 12)})
    if not tiers:
        raise InputError('至少需要一个允许速率档')
    max_pause = integer(row.get('max_pause_minutes'), '最长暂停分钟数', 0, MAX_MINUTE)
    delay_limit = integer(row.get('delay_limit_ms'), '端到端时延上限(ms)', 1, 60_000)

    objectives = row.get('objectives', list(OBJECTIVES))
    if not isinstance(objectives, list) or not objectives or any(o not in OBJECTIVES for o in objectives):
        raise InputError(f'目标必须是 {"/".join(OBJECTIVES)} 的非空数组')

    candidates = read_route_candidates(row.get('route_candidates', []), snapshot, source, target)
    roles = [candidate['role'] for candidate in candidates]
    if roles.count('primary') > 1 or roles.count('backup') > 1:
        raise InputError('主用路线与备用路线各自最多声明一条')

    # 以 1 Mbps·分钟 = 60 Mbit 为内部记账单位；需求向上取整到整分钟档位。
    required_units = (volume_mbit + 59) // 60
    return {
        'id': ident,
        'name': text(row.get('name', ident), '传输任务名称'),
        'source': source,
        'target': target,
        'volume_mb': volume_mb,
        'volume_mbit': volume_mbit,
        'required_units': required_units,
        'earliest_start': earliest,
        'latest_finish': latest,
        'rate_tiers': tiers,
        'max_pause_minutes': max_pause,
        'delay_limit_ms': delay_limit,
        'objectives': list(objectives),
        'route_candidates': candidates,
    }


def read_nightshift(payload):
    """校验整份夜班编排输入，返回规范化文档。"""
    data = record(payload, '夜班编排输入')
    if type(data.get('version')) is not int or data['version'] != 1:
        raise InputError('夜班编排输入规约版本必须为 1')
    snapshot = read_snapshot(data.get('snapshot'))
    online_plan = read_plan(record(data.get('online_plan'), '在线业务草案'), snapshot)
    transfer = read_transfer(data.get('transfer'), snapshot, online_plan['window'])
    return {
        'version': 1,
        'kind': 'linkweir-nightshift',
        'name': text(data.get('name', transfer['name']), '夜班编排名称'),
        'snapshot': snapshot,
        'online_plan': online_plan,
        'transfer': transfer,
    }
