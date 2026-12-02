"""从既有在线业务重放派生逐分钟、逐有向线路的剩余容量。

夜班传输不与在线需求争用同一轮分配，而是直接消费
``engine.simulation`` 已经按等级、ID 顺序签出的在线占用：
每个语义切片内线路的 ``cap`` 是物理容量与全部检修限额的最小值，
``used`` 是当段实际承载的在线需求速率，二者之差即夜班可编排余量。
"""
from collections import defaultdict

from ..engine.simulation import simulate
from ..engine.topology import Topology


def online_replay(document):
    """复用既有重放，返回完整对照结果（含维护前/预演、逐票状态）。"""
    return simulate(document['snapshot'], document['online_plan'])


def minute_residual(document, replay):
    """展开为逐分钟余量矩阵。

    返回 ``residual[span_id][minute]``（按绝对分钟下标）以及切片列表，
    切片保留在线票与线路占用，供“状态与原先在线需求一起查看”。
    """
    plan_window = document['online_plan']['window']
    axis_start, axis_end = plan_window['start'], plan_window['end']
    spans = document['snapshot']['spans']
    residual = {edge['id']: [0] * axis_end for edge in spans}
    slices = []
    for row in replay['slices']:
        links = row['rehearsal']['links']
        for minute in range(row['start'], row['end']):
            for edge_id, link in links.items():
                residual[edge_id][minute] = link['cap'] - link['used']
        slices.append({
            'start': row['start'],
            'end': row['end'],
            'tickets': row['rehearsal']['tickets'],
            'links': links,
            'changes': row['changes'],
        })
    return {'start': axis_start, 'end': axis_end, 'residual': residual, 'slices': slices}


def enumerate_paths(topology, source, target, limit=64, max_hops=8):
    """枚举有向简单路径（图很小，用于路线核查与延迟诱饵发现）。"""
    found = []

    def walk(site, visited, path):
        if len(found) >= limit:
            return
        if site == target:
            found.append(tuple(path))
            return
        if len(path) >= max_hops:
            return
        for edge in topology.adjacency.get(site, ()):  # adjacency 已按边 ID 排序
            nxt = edge['target']
            if nxt in visited:
                continue
            visited.add(nxt)
            path.append(edge['id'])
            walk(nxt, visited, path)
            path.pop()
            visited.remove(nxt)

    walk(source, {source}, [])
    return [list(path) for path in found]


def audit_routes(document, residual_model):
    """核查全部候选路线：端到端时延、逐段时延与各速率档可行窗口。"""
    transfer = document['transfer']
    topology = Topology(document['snapshot'])
    spans = topology.spans
    es, lf = transfer['earliest_start'], transfer['latest_finish']
    residual = residual_model['residual']

    declared = {tuple(c['path']): c for c in transfer['route_candidates']}
    paths = []
    seen = set()
    for candidate in transfer['route_candidates']:
        key = tuple(candidate['path'])
        if key not in seen:
            seen.add(key)
            paths.append((candidate['path'], candidate['id'], candidate['role'], 'declared'))
    for path in enumerate_paths(topology, transfer['source'], transfer['target']):
        key = tuple(path)
        if key in seen:
            continue
        seen.add(key)
        paths.append((path, f'discovered-{len(paths) + 1}', 'candidate', 'discovered'))

    routes = []
    for path, route_id, role, source_kind in paths:
        segments = []
        cumulative = 0
        for span_id in path:
            delay = spans[span_id]['delay']
            cumulative += delay
            segments.append({'span': span_id, 'delay_ms': delay, 'cumulative_delay_ms': cumulative})
        total_delay = cumulative
        delay_ok = total_delay <= transfer['delay_limit_ms']

        tier_windows = {}
        tier_minutes = {}
        for tier in transfer['rate_tiers']:
            ok = [False] * lf
            for minute in range(es, lf):
                if all(residual[span_id][minute] >= tier for span_id in path):
                    ok[minute] = True
            windows = []
            minute = es
            feasible_minutes = 0
            while minute < lf:
                if not ok[minute]:
                    minute += 1
                    continue
                begin = minute
                while minute < lf and ok[minute]:
                    minute += 1
                end = minute
                windows.append([begin, end])
                feasible_minutes += end - begin
            tier_windows[str(tier)] = windows
            tier_minutes[str(tier)] = feasible_minutes

        bottleneck_idle = 0
        for minute in range(es, lf):
            bottleneck_idle += min(residual[span_id][minute] for span_id in path)

        routes.append({
            'id': route_id,
            'role': role,
            'source_kind': source_kind,
            'path': path,
            'delay_ms': total_delay,
            'delay_limit_ms': transfer['delay_limit_ms'],
            'delay_ok': delay_ok,
            'segments': segments,
            'tier_windows': tier_windows,
            'tier_feasible_minutes': tier_minutes,
            'bottleneck_idle_units': bottleneck_idle,
        })

    order = {'primary': 0, 'backup': 1, 'candidate': 2}
    routes.sort(key=lambda route: (order[route['role']], route['delay_ms'], route['id']))
    return routes


def aggregate_idle(document, residual_model, routes):
    """总量视角的空闲核算，用于说明“总空闲够”为什么不等于计划成立。"""
    transfer = document['transfer']
    es, lf = transfer['earliest_start'], transfer['latest_finish']
    residual = residual_model['residual']
    edge_idle_units = {
        edge_id: sum(residual[edge_id][minute] for minute in range(es, lf))
        for edge_id in residual
    }
    declared = {route['role']: route for route in routes if route['source_kind'] == 'declared'}
    primary = declared.get('primary')
    backup = declared.get('backup')
    need = transfer['required_units']
    return {
        'planning_minutes': lf - es,
        'required_units': need,
        'required_mbit': need * 60,
        'edge_idle_units': edge_idle_units,
        'primary_bottleneck_idle_units': primary['bottleneck_idle_units'] if primary else None,
        'backup_bottleneck_idle_units': backup['bottleneck_idle_units'] if backup else None,
        'sum_edge_idle_units': sum(edge_idle_units.values()),
    }
