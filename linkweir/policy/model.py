"""互通策略规约的输入校验与归一化。

输入分三层：
- 站点与线路描述实际网络；每条线路标记自身跨越的区界与方向；
- 业务类别（class）可编入类别组（group），让少量规则复用到很多类别；
- 规则（rule）按「类别/组 × 区界 × 方向」声明允许或禁止的穿越。

同一条实际线路对不同业务类别分别求值，因此一条线路可以承载适用不同
规则的业务。
"""
from ..domain.validation import InputError, code, entries, integer, record, reference, text, unique

DIRECTIONS = ('forward', 'reverse')
EFFECTS = ('allow', 'deny')
# 与既有需求等级一致的签发优先级；新增类别排在其后。
CLASS_ORDER = ('gold', 'silver', 'bronze', 'voice', 'video', 'iot')
SELECTORS = ('class', 'group')


def _selector(row, groups, classes, label):
    kind = row.get('selector')
    if kind not in SELECTORS:
        raise InputError(f'{label} 的 selector 必须是 class 或 group')
    name = code(row.get('name'), f'{label} 名称')
    bucket = classes if kind == 'class' else groups
    if name not in bucket:
        raise InputError(f'{label} 引用了不存在的{ "类别" if kind == "class" else "类别组"} {name}')
    return {'selector': kind, 'name': name}


def read_policy_snapshot(value):
    row = record(value, '互通策略规约')
    if type(row.get('version')) is not int or row['version'] != 1:
        raise InputError('互通策略规约版本必须为 1')

    classes = sorted({code(item, '业务类别') for item in entries(row.get('classes'), '业务类别', 64)})
    if len(classes) < 2:
        raise InputError('至少需要两个业务类别')
    groups = []
    for item in entries(row.get('groups', []), '类别组', 32):
        record(item, '类别组')
        ident = code(item.get('id'), '类别组 ID')
        members = sorted({code(member, '类别组成员') for member in entries(item.get('members'), '类别组成员', 64)})
        missing = [member for member in members if member not in classes]
        if missing:
            raise InputError(f'类别组 {ident} 包含未声明的类别 {missing[0]}')
        if not members:
            raise InputError(f'类别组 {ident} 至少需要一个类别')
        groups.append({'id': ident, 'name': text(item.get('name', ident), '类别组名称'), 'members': members})
    unique(groups, '类别组')
    group_ids = {group['id'] for group in groups}

    zones = []
    for item in entries(row.get('zones'), '区域', 32):
        record(item, '区域')
        zones.append({'id': code(item.get('id'), '区域 ID'),
                      'name': text(item.get('name', item.get('id')), '区域名称')})
    unique(zones, '区域')
    zone_ids = {zone['id'] for zone in zones}
    if len(zones) < 2:
        raise InputError('至少需要两个区域才能形成区界')

    sites = []
    for item in entries(row.get('sites'), '站点', 128):
        record(item, '站点')
        ident = code(item.get('id'), '站点 ID')
        zone = reference(item.get('zone'), '站点所属区域', zone_ids)
        sites.append({'id': ident, 'name': text(item.get('name', ident), '站点名称'),
                      'zone': zone, 'x': integer(item.get('x'), '横坐标', 0, 100),
                      'y': integer(item.get('y'), '纵坐标', 0, 100)})
    unique(sites, '站点')
    site_ids = {site['id'] for site in sites}
    site_zone = {site['id']: site['zone'] for site in sites}

    boundaries = set()
    links = []
    for item in entries(row.get('links'), '线路', 256):
        record(item, '线路')
        ident = code(item.get('id'), '线路 ID')
        source = reference(item.get('source'), '线路源站', site_ids)
        target = reference(item.get('target'), '线路目的站', site_ids)
        if source == target:
            raise InputError('线路不能连接同一站点')
        link = {
            'id': ident, 'name': text(item.get('name', ident), '线路名称'),
            'source': source, 'target': target,
            'capacity': integer(item.get('capacity'), '线路容量', 1, 1_000_000),
            'delay': integer(item.get('delay'), '线路时延', 1, 60_000),
        }
        crossing = item.get('crossing')
        if site_zone[source] == site_zone[target]:
            if crossing is not None:
                raise InputError(f'区内线路 {ident} 不应声明区界穿越')
            link['crossing'] = None
        else:
            cross = record(crossing, f'跨区线路 {ident} 的穿越声明')
            boundary = code(cross.get('boundary'), '区界 ID')
            direction = cross.get('direction')
            if direction not in DIRECTIONS:
                raise InputError(f'线路 {ident} 的穿越方向必须是 forward 或 reverse')
            link['crossing'] = {'boundary': boundary, 'direction': direction,
                                'from_zone': site_zone[source], 'to_zone': site_zone[target]}
            boundaries.add(boundary)
        links.append(link)
    unique(links, '线路')

    rules = []
    for item in entries(row.get('rules'), '穿越规则', 128):
        record(item, '规则')
        ident = code(item.get('id'), '规则 ID')
        boundary = code(item.get('boundary'), '规则适用区界')
        if boundary not in boundaries:
            raise InputError(f'规则 {ident} 引用了网络中不存在的区界 {boundary}')
        direction = item.get('direction')
        if direction not in DIRECTIONS:
            raise InputError(f'规则 {ident} 的方向必须是 forward 或 reverse')
        effect = item.get('effect')
        if effect not in EFFECTS:
            raise InputError(f'规则 {ident} 的效力必须是 allow 或 deny')
        rules.append({
            'id': ident, 'name': text(item.get('name', ident), '规则名称'),
            **_selector(record(item, '规则'), group_ids, classes, f'规则 {ident}'),
            'boundary': boundary, 'direction': direction, 'effect': effect,
        })
    unique(rules, '规则')

    default = row.get('default', 'deny')
    if default not in EFFECTS:
        raise InputError('区界缺省效力必须是 allow 或 deny')

    demands = []
    for item in entries(row.get('demands'), '业务需求', 128):
        record(item, '需求')
        ident = code(item.get('id'), '需求 ID')
        source = reference(item.get('source'), '需求源站', site_ids)
        target = reference(item.get('target'), '需求目的站', site_ids)
        if source == target:
            raise InputError(f'需求 {ident} 的源宿不能相同')
        klass = reference(item.get('class'), '需求业务类别', set(classes))
        demands.append({
            'id': ident, 'name': text(item.get('name', ident), '需求名称'),
            'source': source, 'target': target, 'class': klass,
            'rate': integer(item.get('rate'), '需求速率', 1, 1_000_000),
            'limit': integer(item.get('limit'), '时延上限', 1, 60_000),
        })
    unique(demands, '需求')

    return {
        'version': 1,
        'name': text(row.get('name'), '规约名称'),
        'classes': classes, 'groups': sorted(groups, key=lambda group: group['id']),
        'zones': sorted(zones, key=lambda zone: zone['id']),
        'sites': sorted(sites, key=lambda site: site['id']),
        'links': sorted(links, key=lambda link: link['id']),
        'rules': sorted(rules, key=lambda rule: rule['id']),
        'default': default,
        'demands': sorted(demands, key=lambda demand: demand['id']),
    }
