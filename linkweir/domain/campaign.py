from .demand import TIERS
from .interval import MAX_MINUTE
from .validation import InputError, code, entries, integer, record, reference, text, unique

MAX_CYCLES = 14
MAX_JOBS = 24
CYCLE_FIELDS = {'id', 'team', 'start', 'end', 'quotas'}
JOB_FIELDS = {'id', 'name', 'span', 'tier', 'duration', 'start'}


def _fields(row, allowed, label):
    extra = set(row) - allowed
    if extra:
        raise InputError(f"{label} 含未知字段：{'、'.join(sorted(extra))}")


def read_quotas(value, label):
    row = record(value, label)
    extra = set(row) - set(TIERS)
    if extra:
        raise InputError(f"{label} 含未知业务等级：{'、'.join(sorted(extra))}")
    return {tier: integer(row.get(tier, 0), f'{label} {tier} 额度', 0, MAX_MINUTE)
            for tier in TIERS}


def read_cycles(value):
    cycles = []
    for row in entries(value, '周期', MAX_CYCLES):
        record(row, '周期')
        _fields(row, CYCLE_FIELDS, '周期')
        ident = code(row.get('id'), '周期 ID')
        team = code(row.get('team', 'main'), '周期班组')
        start = integer(row.get('start'), '周期开始', 0, MAX_MINUTE - 1)
        end = integer(row.get('end'), '周期结束', start + 1, MAX_MINUTE)
        cycles.append({'id': ident, 'team': team, 'start': start, 'end': end,
                       'quotas': read_quotas(row.get('quotas'), f'周期 {ident} 额度')})
    unique(cycles, '周期')
    if len(cycles) < 2:
        raise InputError('排程至少需要两个周期')
    cycles.sort(key=lambda cycle: (cycle['start'], cycle['id']))
    for left, right in zip(cycles, cycles[1:]):
        if left['end'] != right['start']:
            raise InputError(f"周期 {left['id']} 与 {right['id']} 必须首尾相接且不重叠")
    return cycles


def read_jobs(value, snapshot, cycles):
    spans = {edge['id']: edge for edge in snapshot['spans']}
    limit = cycles[-1]['end'] - cycles[0]['start']
    jobs = []
    for row in entries(value, '检修作业', MAX_JOBS):
        record(row, '检修作业')
        _fields(row, JOB_FIELDS, '检修作业')
        ident = code(row.get('id'), '作业 ID')
        span = reference(row.get('span'), '检修线路', spans)
        tier = row.get('tier')
        if tier not in TIERS:
            raise InputError(f"作业 {ident} 需要有效的业务等级")
        anchor = integer(row.get('start'), f'作业 {ident} 起点提示', 0, limit - 1)
        duration = integer(row.get('duration'), '作业时长', 1, limit)
        if duration > limit:
            raise InputError(f"作业 {ident} 时长超出排程全期")
        jobs.append({
            'id': ident, 'name': text(row.get('name', ident), '作业名称'), 'span': span,
            'tier': tier, 'duration': duration, 'anchor': anchor,
            'risks': list(spans[span]['risks']),
        })
    unique(jobs, '检修作业')
    return sorted(jobs, key=lambda job: (job['anchor'], job['id']))


def read_campaign(value, snapshot):
    row = record(value, '排程')
    _fields(row, {'name', 'gap', 'cycles', 'jobs'}, '排程')
    cycles = read_cycles(row.get('cycles'))
    horizon = (cycles[0]['start'], cycles[-1]['end'])
    return {
        'name': text(row.get('name'), '排程名称'),
        'gap': integer(row.get('gap'), '风险空挡', 0, MAX_MINUTE),
        'cycles': cycles,
        'jobs': read_jobs(row.get('jobs'), snapshot, cycles),
    }


def horizon(campaign):
    return campaign['cycles'][0]['start'], campaign['cycles'][-1]['end']
