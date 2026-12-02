"""按显式交界表拼接各班局部台账。

每个班持有独立的 ``{"snapshot": ..., "plan": ...}`` 台账文件；交界表显式
声明站点合一（异名同站）、跨区需求与联合检修计划。拼接输出确定性的
合并拓扑、合并计划以及记录每个合并 ID 来源的拼接清单：

- 台账对象合并后命名为 ``{班}_{本地ID}``，同名线号与同名站点不会混淆；
- 交界点（合一站点）使用交界表中的 ID，不含下划线；
- 交界表内的跨区引用写作 ``{班}:{本地ID}``，指向合一站点时任一侧的
  本地名都解析到同一交界站点。
"""
import argparse
import json
import sys
from pathlib import Path, PurePosixPath

from .domain.demand import TIERS
from .domain.interval import interval
from .domain.plan import read_plan
from .domain.snapshot import read_snapshot
from .domain.validation import InputError, code, entries, integer, record, text
from .vault.canonical import digest


def tagged(value, label):
    ident = code(value, label)
    if '_' in ident:
        raise InputError(f'{label} 不能包含下划线')
    return ident


def qualify(region, local):
    ident = f'{region}_{local}'
    if len(ident) > 48:
        raise InputError(f'合并 ID 超出 48 字符：{ident}')
    return ident


def optional_integer(value, label, low, high):
    return None if value is None else integer(value, label, low, high)


def reference_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise InputError(f'{label} 需要 班:本地ID 或交界点引用')
    return value.strip()


def ledger_location(value, label):
    if not isinstance(value, str) or not value:
        raise InputError(f'{label} 需要相对路径')
    path = PurePosixPath(value)
    if path.is_absolute() or '..' in path.parts:
        raise InputError(f'{label} 不能越出交界表所在目录')
    return value


def read_regions(value):
    row = record(value, '交界表区域')
    if not 2 <= len(row) <= 8:
        raise InputError('交界表需要 2–8 个班')
    regions = {}
    for region in sorted(row):
        tagged(region, '班代码')
        spec = record(row[region], f'班 {region}')
        regions[region] = {'ledger': ledger_location(spec.get('ledger'), f'班 {region} 台账路径')}
    return regions


def read_junctions(value, regions):
    junctions = []
    ids, membered = set(), set()
    for entry in entries(value, '交界点', 32):
        record(entry, '交界点')
        ident = tagged(entry.get('id'), '交界点 ID')
        if ident in ids:
            raise InputError(f'交界点 ID 不能重复：{ident}')
        ids.add(ident)
        members, member_regions = [], set()
        for row in entries(entry.get('members'), '交界成员', 8):
            record(row, '交界成员')
            region = row.get('region')
            if region not in regions:
                raise InputError(f'交界成员引用了未声明的班：{region}')
            if region in member_regions:
                raise InputError(f'交界点 {ident} 中班 {region} 重复')
            member_regions.add(region)
            site = code(row.get('site'), '交界成员站点')
            if (region, site) in membered:
                raise InputError(f'站点 {region}:{site} 出现在多个交界点')
            membered.add((region, site))
            members.append({'region': region, 'site': site})
        if len(members) < 2:
            raise InputError(f'交界点 {ident} 至少需要两个成员站点')
        junctions.append({
            'id': ident,
            'name': None if entry.get('name') is None else text(entry['name'], '交界点名称'),
            'x': optional_integer(entry.get('x'), '交界点横坐标', 0, 100),
            'y': optional_integer(entry.get('y'), '交界点纵坐标', 0, 100),
            'members': members,
        })
    return junctions


def read_shared_demands(value):
    demands = []
    for row in entries(value, '跨区需求', 80):
        record(row, '跨区需求')
        ident = code(row.get('id'), '需求 ID')
        tier = row.get('tier')
        if tier not in TIERS:
            raise InputError(f'需求 {ident} 需要有效的业务等级')
        demands.append({
            'id': ident, 'name': text(row.get('name', ident), '需求名称'),
            'source': reference_text(row.get('source'), '需求源站'),
            'target': reference_text(row.get('target'), '需求目的站'),
            'tier': tier,
            'rate': integer(row.get('rate'), '需求速率', 1, 100_000),
            'limit': integer(row.get('limit'), '时延上限', 1, 60_000),
            **interval(row, f'需求 {ident}'),
        })
    return demands


def read_shared_plan(value):
    row = record(value, '联合计划')
    name = text(row.get('name'), '联合计划名称')
    window = interval(record(row.get('window'), '观察期'), '观察期')
    orders = []
    for entry in entries(row.get('orders', []), '检修作业', 48):
        record(entry, '检修作业')
        ident = code(entry.get('id'), '作业 ID')
        orders.append({
            'id': ident, 'name': text(entry.get('name', ident), '作业名称'),
            'span': reference_text(entry.get('span'), '检修线路'),
            'cap': integer(entry.get('cap'), '检修限额', 0, 100_000),
            **interval(entry, f'作业 {ident}', (window['start'], window['end'])),
        })
    bindings = []
    for entry in entries(row.get('bindings', []), '固定路径', 80):
        record(entry, '固定路径')
        bindings.append({
            'demand': reference_text(entry.get('demand'), '绑定需求'),
            'path': [reference_text(span, '绑定线路') for span in entries(entry.get('path'), '路径', 63)],
        })
    return {'name': name, 'window': window, 'orders': orders, 'bindings': bindings}


def read_junction(value):
    row = record(value, '交界表')
    if type(row.get('version')) is not int or row['version'] != 1:
        raise InputError('交界表规约版本必须为 1')
    regions = read_regions(row.get('regions'))
    return {
        'version': 1,
        'name': text(row.get('name'), '交界表名称'),
        'regions': regions,
        'junctions': read_junctions(row.get('junctions', []), regions),
        'demands': read_shared_demands(row.get('demands', [])),
        'plan': read_shared_plan(row.get('plan')),
    }


def stitch(junction, ledgers_value):
    """把规范化交界表和各班原始台账拼成合并拓扑、计划与拼接清单。"""
    regions = junction['regions']
    rows = record(ledgers_value, '台账集合')
    if set(rows) != set(regions):
        raise InputError('台账集合必须与交界表声明的班一致')
    ledgers = {}
    for region in sorted(regions):
        row = record(rows[region], f'班 {region} 台账')
        snapshot = read_snapshot(row.get('snapshot'))
        plan = read_plan(row['plan'], snapshot) if row.get('plan') is not None else {'orders': [], 'bindings': []}
        ledgers[region] = {'snapshot': snapshot, 'plan': plan}

    member_of = {(m['region'], m['site']): j['id'] for j in junction['junctions'] for m in j['members']}
    local_sites = {(region, site['id']): site for region in regions for site in ledgers[region]['snapshot']['sites']}
    sites, site_map, site_origin = {}, {}, {}
    for (region, local), site in sorted(local_sites.items()):
        merged = member_of.get((region, local))
        if merged is None:
            merged = qualify(region, local)
            sites[merged] = {'id': merged, 'name': site['name'], 'x': site['x'], 'y': site['y']}
        site_map[(region, local)] = merged
        site_origin.setdefault(merged, []).append({'region': region, 'local': local, 'name': site['name']})
    for joint in junction['junctions']:
        first = None
        for member in joint['members']:
            first = local_sites.get((member['region'], member['site']))
            if first is None:
                raise InputError(f"交界点 {joint['id']} 引用了不存在的站点 {member['region']}:{member['site']}")
        sites[joint['id']] = {
            'id': joint['id'],
            'name': joint['name'] if joint['name'] is not None else first['name'],
            'x': joint['x'] if joint['x'] is not None else first['x'],
            'y': joint['y'] if joint['y'] is not None else first['y'],
        }

    spans, span_map, span_origin = [], {}, []
    for region in sorted(regions):
        for span in ledgers[region]['snapshot']['spans']:
            merged = qualify(region, span['id'])
            span_map[(region, span['id'])] = merged
            spans.append({
                'id': merged,
                'source': site_map[(region, span['source'])],
                'target': site_map[(region, span['target'])],
                'capacity': span['capacity'],
                'delay': span['delay'],
                'risks': sorted(qualify(region, risk) for risk in span['risks']),
            })
            span_origin.append({'id': merged, 'from': {'region': region, 'local': span['id']}})

    demands, demand_map, demand_origin = [], {}, []
    for region in sorted(regions):
        for demand in ledgers[region]['snapshot']['demands']:
            merged = qualify(region, demand['id'])
            demand_map[(region, demand['id'])] = merged
            demands.append({**demand, 'id': merged,
                            'source': site_map[(region, demand['source'])],
                            'target': site_map[(region, demand['target'])]})
            demand_origin.append({'id': merged, 'from': {'region': region, 'local': demand['id']}})

    junction_ids = {joint['id'] for joint in junction['junctions']}
    shared_ids = {demand['id'] for demand in junction['demands']}

    def site_ref(value, label):
        if ':' in value:
            region, _, local = value.partition(':')
            if region not in regions:
                raise InputError(f'{label} 引用了未声明的班：{region}')
            if (region, local) not in site_map:
                raise InputError(f'{label} 引用了不存在的站点：{value}')
            return site_map[(region, local)]
        if value not in junction_ids:
            raise InputError(f'{label} 需要交界点或 班:站点 引用：{value}')
        return value

    def span_ref(value, label):
        if ':' not in value:
            raise InputError(f'{label} 需要 班:线号 引用：{value}')
        region, _, local = value.partition(':')
        if region not in regions:
            raise InputError(f'{label} 引用了未声明的班：{region}')
        if (region, local) not in span_map:
            raise InputError(f'{label} 引用了不存在的线路：{value}')
        return span_map[(region, local)]

    def demand_ref(value, label):
        if ':' in value:
            region, _, local = value.partition(':')
            if region not in regions:
                raise InputError(f'{label} 引用了未声明的班：{region}')
            if (region, local) not in demand_map:
                raise InputError(f'{label} 引用了不存在的需求：{value}')
            return demand_map[(region, local)]
        if value not in shared_ids:
            raise InputError(f'{label} 需要跨区需求或 班:需求 引用：{value}')
        return value

    for demand in junction['demands']:
        demands.append({**demand,
                        'source': site_ref(demand['source'], '需求源站'),
                        'target': site_ref(demand['target'], '需求目的站')})
        demand_origin.append({'id': demand['id'], 'from': 'junction'})

    orders, order_origin = [], []
    for region in sorted(regions):
        for order in ledgers[region]['plan']['orders']:
            merged = qualify(region, order['id'])
            orders.append({'id': merged, 'name': order['name'],
                           'span': span_map[(region, order['span'])],
                           'cap': order['cap'], 'start': order['start'], 'end': order['end']})
            order_origin.append({'id': merged, 'from': {'region': region, 'local': order['id']}})
    for order in junction['plan']['orders']:
        orders.append({'id': order['id'], 'name': order['name'],
                       'span': span_ref(order['span'], '检修线路'),
                       'cap': order['cap'], 'start': order['start'], 'end': order['end']})
        order_origin.append({'id': order['id'], 'from': 'junction'})

    bindings, binding_origin = [], []
    for region in sorted(regions):
        for binding in ledgers[region]['plan']['bindings']:
            merged = demand_map[(region, binding['demand'])]
            bindings.append({'demand': merged,
                             'path': [span_map[(region, span)] for span in binding['path']]})
            binding_origin.append({'demand': merged, 'from': {'region': region, 'local': binding['demand']}})
    for binding in junction['plan']['bindings']:
        merged = demand_ref(binding['demand'], '绑定需求')
        bindings.append({'demand': merged,
                         'path': [span_ref(span, '绑定线路') for span in binding['path']]})
        binding_origin.append({'demand': merged, 'from': 'junction'})

    snapshot = read_snapshot({
        'version': 1, 'name': junction['name'],
        'sites': sorted(sites.values(), key=lambda site: site['id']),
        'spans': spans, 'demands': demands,
    })
    plan = read_plan({
        'name': junction['plan']['name'], 'window': junction['plan']['window'],
        'orders': orders, 'bindings': bindings,
    }, snapshot)
    manifest = {
        'version': 1,
        'name': f"{junction['name']} · 拼接清单",
        'junction_digest': digest(junction),
        'regions': {region: {'ledger': regions[region]['ledger'],
                             'snapshot_digest': digest(ledgers[region]['snapshot']),
                             'plan_digest': digest(ledgers[region]['plan'])}
                    for region in sorted(regions)},
        'sites': [{'id': ident, 'from': sources} for ident, sources in sorted(site_origin.items())],
        'spans': sorted(span_origin, key=lambda row: row['id']),
        'demands': sorted(demand_origin, key=lambda row: row['id']),
        'orders': sorted(order_origin, key=lambda row: row['id']),
        'bindings': sorted(binding_origin, key=lambda row: row['demand']),
    }
    return {'snapshot': snapshot, 'plan': plan, 'manifest': manifest}


def build(junction_value, ledgers_value):
    """校验交界表与台账原始对象并完成拼接。"""
    return stitch(read_junction(junction_value), ledgers_value)


def read_json_file(path, label):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise InputError(f'{label}不存在：{path}') from None
    except (ValueError, RecursionError) as exc:
        raise InputError(f'{label}不是有效的 JSON：{path}') from exc


def load(junction_path):
    """从交界表文件读取其引用的台账并完成拼接。"""
    junction_path = Path(junction_path)
    junction = read_junction(read_json_file(junction_path, '交界表'))
    ledgers = {region: read_json_file(junction_path.parent / spec['ledger'], f'班 {region} 台账')
               for region, spec in junction['regions'].items()}
    return stitch(junction, ledgers)


def main(argv=None):
    parser = argparse.ArgumentParser(description='按显式交界表拼接各班局部台账')
    parser.add_argument('junction', help='交界表 JSON 路径')
    parser.add_argument('-o', '--out', help='合并输出路径（默认写到标准输出）')
    args = parser.parse_args(argv)
    try:
        document = load(args.junction)
    except InputError as exc:
        print(f'拼接失败：{exc}', file=sys.stderr)
        return 2
    data = json.dumps(document, ensure_ascii=False, indent=2) + '\n'
    if args.out:
        Path(args.out).write_text(data, encoding='utf-8')
    else:
        sys.stdout.write(data)
    return 0


if __name__ == '__main__':
    sys.exit(main())
