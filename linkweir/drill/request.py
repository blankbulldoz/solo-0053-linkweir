"""批量风险组演练的请求契约与场景构造。

三种约束模式（同一批请求可同时要求多种模式，每个“组 × 模式”是一份独立结果）：

- ``solo``  仅演练该风险组整组退出，不叠加草案检修、不叠加额外线路；
- ``extra`` 组退出之外，再让指定的一条线路在观察窗半程（默认中点）退出；
- ``plan``  组退出之上，原定检修草案的全部作业仍然生效。

三种模式都沿用草案中的固定路径绑定（绑定属于路由策略，不是检修扰动）。
"""

from ..domain.interval import MAX_MINUTE, interval
from ..domain.plan import read_plan
from ..domain.validation import InputError, code, entries, integer, record, reference

MODES = ('solo', 'extra', 'plan')
MODE_LABELS = {
    'solo': '仅演练该风险组',
    'extra': '叠加半程退出的额外线路',
    'plan': '叠加原定检修仍在执行',
}

ARTIFACT_KIND = 'linkweir-risk-group-drill-artifact/v1'
RESULT_KIND = 'linkweir-risk-group-drill-result/v1'
BATCH_KIND = 'linkweir-risk-batch-result/v1'

DEFAULT_WINDOW = {'start': 0, 'end': 120}
MAX_GROUPS = 200


def registered_groups(snapshot):
    """已登记物理风险组：拓扑线路 ``risks`` 标签的并集，按 ID 排序。"""
    groups = set()
    for span in snapshot['spans']:
        groups.update(span.get('risks', []))
    return sorted(groups)


def group_members(snapshot, group_id):
    return sorted(span['id'] for span in snapshot['spans'] if group_id in span.get('risks', []))


def _read_window(value, plan):
    if value is not None:
        return interval(record(value, '观察期'), '观察期', (0, MAX_MINUTE))
    if plan is not None:
        return dict(plan['window'])
    return dict(DEFAULT_WINDOW)


def read_extra(value, snapshot, window):
    row = record(value, '额外退出线路')
    spans = {span['id']: span for span in snapshot['spans']}
    span_id = reference(row.get('span'), '额外线路', spans)
    cap = integer(row.get('cap', 0), '额外线路限额', 0, spans[span_id]['capacity'])
    wstart, wend = window['start'], window['end']
    if wend - wstart < 2:
        raise InputError('观察窗至少需要 2 分钟才能安排半程退出')
    midpoint = (wstart + wend) // 2  # 半程：窗口中点（整数分钟）
    start = integer(row.get('start', midpoint), '额外线路退出时刻', wstart + 1, wend - 1)
    end = integer(row.get('end', wend), '额外线路结束时刻', start + 1, wend)
    if not wstart < start < end <= wend:
        raise InputError('额外线路退出区间必须落在观察期内且 start < end')
    return {'span': span_id, 'start': start, 'end': end, 'cap': cap}


def read_drill_request(payload, snapshot):
    """校验批量演练请求，返回规范化请求。

    请求字段：``window``、``plan``（原始草案）、``modes``、``groups``
    （``"all"`` 或组 ID 列表）、``extra``。
    """
    row = record(payload, '批量演练请求')
    plan = read_plan(row['plan'], snapshot) if isinstance(row.get('plan'), dict) else None
    if row.get('plan') is not None and plan is None:
        raise InputError('plan 必须是草案对象')
    window = _read_window(row.get('window'), plan)

    modes = row.get('modes', ['solo'])
    modes = entries(modes, '约束模式', len(MODES))
    if not modes or any(mode not in MODES for mode in modes):
        raise InputError(f'约束模式必须是 {"/".join(MODES)} 之一')
    if len(set(modes)) != len(modes):
        raise InputError('约束模式不能重复')
    modes = tuple(modes)

    known = set(registered_groups(snapshot))
    raw_groups = row.get('groups', 'all')
    if raw_groups == 'all':
        groups = registered_groups(snapshot)
    else:
        chosen = entries(raw_groups, '风险组', MAX_GROUPS)
        groups = []
        for item in chosen:
            ident = code(item, '风险组 ID')
            if ident not in known:
                raise InputError(f'风险组未登记：{ident}')
            if ident not in groups:
                groups.append(ident)
        if not groups:
            raise InputError('至少选择一个风险组')

    extra = None
    if row.get('extra') is not None:
        extra = read_extra(row['extra'], snapshot, window)
    if 'extra' in modes and extra is None:
        raise InputError('选择 extra 约束时必须指定 extra 额外线路')

    return {'window': window, 'plan': plan, 'modes': modes, 'groups': groups, 'extra': extra}


def drill_spec(request, mode, group):
    """构造单个“组 × 模式”的可复算规格（随组证据一起封存）。"""
    return {
        'window': dict(request['window']),
        'mode': mode,
        'group': group,
        'extra': dict(request['extra']) if mode == 'extra' and request.get('extra') else None,
        'plan': request['plan'],
    }


def context_orders(spec):
    """该约束模式下、不含被演练组退出的环境作业。"""
    mode = spec['mode']
    window = spec['window']
    if mode == 'solo':
        return []
    if mode == 'extra':
        extra = spec['extra']
        if not extra:
            raise InputError('extra 模式缺少额外线路规格')
        return [{
            'id': f"drill-extra-{extra['span']}",
            'name': f"半程额外退出 {extra['span']}",
            'span': extra['span'], 'start': extra['start'], 'end': extra['end'],
            'cap': extra['cap'],
        }]
    if mode == 'plan':
        plan = spec.get('plan')
        if not plan:
            raise InputError('plan 模式需要原定检修草案')
        return [dict(order) for order in plan['orders']]
    raise InputError(f'未知约束模式：{mode}')


def group_orders(snapshot, group_id, window):
    """把一个物理风险组的全部成员线路在整个观察窗内置零（整组退出）。"""
    members = group_members(snapshot, group_id)
    return [{
        'id': f'drill-out-{group_id}-{span_id}',
        'name': f'风险组 {group_id} 退出 {span_id}',
        'span': span_id, 'start': window['start'], 'end': window['end'], 'cap': 0,
    } for span_id in members]


def bindings_map(spec):
    plan = spec.get('plan') or {}
    return {item['demand']: list(item['path']) for item in plan.get('bindings', [])}
