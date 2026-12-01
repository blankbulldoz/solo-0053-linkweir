"""检修班组排程的输入语义与半开区间工具。

时刻全部为相对七天观察窗起点的整数分钟。区间统一采用半开约定
``[start, end)``：持续分钟数等于 ``end - start``；一个作业在 ``t`` 结束、
另一个在 ``t`` 开始属于端点相接，不算重叠。观察窗上限与网络预演一致，
为 7 * 24 * 60 = 10_080 分钟。
"""
from .validation import InputError, code, integer, text

CREW_SCHEMA = 'linkweir.crew-scenario/1'
CREW_WINDOW_MAX = 10_080
CREW_MAX_JOBS = 12
CREW_MAX_RESOURCES = 16
CREW_MAX_BOUNDARIES = 2_048
CREW_MAX_DESCRIPTION = 300


def clock_label(minute):
    """把窗内分钟格式化为 ``第N天 HH:MM``（天从 1 起算）。"""
    minute = int(minute)
    day = minute // 1_440 + 1
    within = minute % 1_440
    return f'第{day}天 {within // 60:02d}:{within % 60:02d}'


def duration_label(minutes):
    minutes = int(minutes)
    hours, rest = divmod(minutes, 60)
    if hours and rest:
        return f'{hours}小时{rest}分'
    if hours:
        return f'{hours}小时'
    return f'{rest}分钟'


def _topological_order(jobs):
    """按前置关系返回稳定拓扑序；存在环时抛出 InputError。"""
    ids = [job['id'] for job in jobs]
    known = set(ids)
    remaining = {job['id']: list(job['prerequisites']) for job in jobs}
    ordered = []
    while remaining:
        ready = [jid for jid in ids if jid in remaining and not remaining[jid]]
        if not ready:
            cyclic = sorted(remaining)
            raise InputError(f'作业前置条件存在环，无法排程：{"、".join(cyclic)}')
        jid = ready[0]
        ordered.append(jid)
        del remaining[jid]
        for deps in remaining.values():
            if jid in deps:
                deps.remove(jid)
    return ordered


def read_crew_scenario(payload):
    """校验并规范化排程场景。结构性错误抛 InputError（HTTP 400）。"""
    if not isinstance(payload, dict):
        raise InputError('排程场景必须是对象')

    name = payload.get('name', '检修班组排程')
    if name is None:
        name = '检修班组排程'
    name = text(name, '场景名称')

    description = payload.get('description', '')
    if description is None:
        description = ''
    if not isinstance(description, str) or len(description) > CREW_MAX_DESCRIPTION:
        raise InputError(f'场景说明必须为不超过 {CREW_MAX_DESCRIPTION} 字的字符串')
    description = description.strip()

    window = payload.get('window')
    if not isinstance(window, dict):
        raise InputError('需要观察窗 window: {start, end}')
    w0 = integer(window.get('start'), '观察窗开始', 0, CREW_WINDOW_MAX - 1)
    w1 = integer(window.get('end'), '观察窗结束', w0 + 1, CREW_WINDOW_MAX)
    if w1 - w0 > CREW_WINDOW_MAX:
        raise InputError('观察窗长度不得超过 10080 分钟（七天）')

    crew_limit = integer(payload.get('crew_limit', 2), '同时作业班组上限', 1, 12)

    # 已知边界：显式边界列表与/或整点网格展开，再并入窗端。
    boundary_values = set()
    grid = payload.get('boundary_grid')
    if grid is not None:
        grid = integer(grid, '已知边界网格（分钟）', 1, 1_440)
        boundary_values.update(range(w0, w1 + 1, grid))
        boundary_values.add(w1)
    raw_boundaries = payload.get('boundaries', [])
    if raw_boundaries is None:
        raw_boundaries = []
    if not isinstance(raw_boundaries, list) or len(raw_boundaries) > CREW_MAX_BOUNDARIES:
        raise InputError(f'已知边界必须为数组，最多 {CREW_MAX_BOUNDARIES} 项')
    for value in raw_boundaries:
        boundary_values.add(integer(value, '已知边界', w0, w1))
    boundary_values.update((w0, w1))
    boundaries = sorted(boundary_values)

    raw_resources = payload.get('resources', [])
    if not isinstance(raw_resources, list) or len(raw_resources) > CREW_MAX_RESOURCES:
        raise InputError(f'承载资源必须为数组，最多 {CREW_MAX_RESOURCES} 项')
    resources = []
    resource_ids = set()
    for row in raw_resources:
        if not isinstance(row, dict):
            raise InputError('承载资源必须是对象')
        rid = code(row.get('id'), '承载资源 ID')
        if rid in resource_ids:
            raise InputError(f'承载资源 ID 重复：{rid}')
        resource_ids.add(rid)
        capacity = integer(row.get('capacity'), f'资源 {rid} 容量', 1, 10**9)
        unit = row.get('unit', '单位')
        if unit is None:
            unit = '单位'
        unit = text(unit, f'资源 {rid} 单位')
        rname = row.get('name') or rid
        rname = text(rname, f'资源 {rid} 名称')
        resources.append({'id': rid, 'name': rname, 'capacity': capacity, 'unit': unit})

    raw_jobs = payload.get('jobs')
    if not isinstance(raw_jobs, list) or not 1 <= len(raw_jobs) <= CREW_MAX_JOBS:
        raise InputError(f'作业必须为 1–{CREW_MAX_JOBS} 项的数组')

    jobs = []
    job_ids = set()
    for row in raw_jobs:
        if not isinstance(row, dict):
            raise InputError('作业必须是对象')
        jid = code(row.get('id'), '作业 ID')
        if jid in job_ids:
            raise InputError(f'作业 ID 重复：{jid}')
        job_ids.add(jid)
        jname = text(row.get('name') or jid, f'作业 {jid} 名称')
        earliest = integer(row.get('earliest'), f'作业 {jid} 最早开工', w0, w1 - 1)
        duration = integer(row.get('duration'), f'作业 {jid} 持续分钟', 1, w1 - w0)
        deadline = integer(row.get('deadline'), f'作业 {jid} 截止点', w0, w1)
        if earliest + duration > w1:
            raise InputError(f'作业 {jid} 的最早开工 + 持续时间超出观察窗结束 {w1}')
        crew = integer(row.get('crew', 1), f'作业 {jid} 占用班组数', 1, crew_limit)

        raw_prereqs = row.get('prerequisites', [])
        if not isinstance(raw_prereqs, list) or len(raw_prereqs) > CREW_MAX_JOBS:
            raise InputError(f'作业 {jid} 前置条件必须为数组')
        prerequisites = []
        for ref in raw_prereqs:
            pid = code(ref, f'作业 {jid} 的前置 ID')
            if pid not in prerequisites:
                prerequisites.append(pid)

        raw_loads = row.get('loads', {})
        if not isinstance(raw_loads, dict):
            raise InputError(f'作业 {jid} 的 loads 必须是对象')
        loads = {}
        for rid, value in raw_loads.items():
            rid = code(rid, f'作业 {jid} 引用的资源 ID')
            if rid not in resource_ids:
                raise InputError(f'作业 {jid} 引用了不存在的承载资源 {rid}')
            loads[rid] = integer(value, f'作业 {jid} 对 {rid} 的占用', 0, 10**9)

        jobs.append({
            'id': jid,
            'name': jname,
            'earliest': earliest,
            'duration': duration,
            'deadline': deadline,
            'crew': crew,
            'prerequisites': prerequisites,
            'loads': loads,
        })

    for job in jobs:
        for pid in job['prerequisites']:
            if pid not in job_ids:
                raise InputError(f'作业 {job["id"]} 引用了不存在的前置作业 {pid}')
    _topological_order(jobs)

    return {
        'schema': CREW_SCHEMA,
        'name': name,
        'description': description,
        'window': {'start': w0, 'end': w1},
        'crew_limit': crew_limit,
        'boundary_grid': grid if grid is not None else None,
        'boundaries': boundaries,
        'resources': resources,
        'jobs': jobs,
    }


def starts_from_schedule(payload):
    """从核验请求中取出 ``{job_id: start_minute}``，容忍 assignments 或映射两种形态。"""
    if not isinstance(payload, dict):
        raise InputError('排法必须是对象')
    if 'assignments' in payload:
        rows = payload['assignments']
        if not isinstance(rows, list) or not rows:
            raise InputError('schedule.assignments 必须为非空数组')
        starts = {}
        for row in rows:
            if not isinstance(row, dict):
                raise InputError('排法条目必须是对象')
            jid = code(row.get('id'), '排法作业 ID')
            if jid in starts:
                raise InputError(f'排法中作业 {jid} 出现多次')
            starts[jid] = integer(row.get('start'), f'作业 {jid} 开工分钟', 0, CREW_WINDOW_MAX)
        return starts
    if not payload:
        raise InputError('排法不能为空')
    return {jid: integer(value, f'作业 {jid} 开工分钟', 0, CREW_WINDOW_MAX)
            for jid, value in payload.items()}
