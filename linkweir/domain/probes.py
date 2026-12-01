"""合成端到端探针笔记的输入规约与规范化。

笔记是值班员离线校准的输入：带误差区间的端到端观测、候选路径、当天可用线路
以及与检修草案同语义的维护窗口。所有时延以毫秒计，区间端点为浮点数。
"""
import math

from .validation import InputError, code, entries, integer, record, text, unique

MAX_SPANS = 160
MAX_PATHS = 64
MAX_OBSERVATIONS = 200
MAX_ORDERS = 48
MAX_PATHS_PER_OBSERVATION = 16


def _finite_number(value, label, low=0.0, high=60_000.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise InputError(f'{label} 必须是有限数值')
    result = float(value)
    if result < low or result > high:
        raise InputError(f'{label} 必须在 {low:g}–{high:g} 之间')
    return result


def _interval(value, label):
    if not isinstance(value, list) or len(value) != 2:
        raise InputError(f'{label} 需要形如 [下限, 上限] 的二元数组')
    low = _finite_number(value[0], f'{label} 下限')
    high = _finite_number(value[1], f'{label} 上限')
    if high <= 0:
        raise InputError(f'{label} 上限必须为正')
    if low > high + 1e-9:
        raise InputError(f'{label} 下限不能大于上限')
    return [round(low, 6), round(high, 6)]


def _note_text(value, label, limit=200):
    if value is None:
        return ''
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or any(ord(c) < 32 for c in value):
        raise InputError(f'{label} 必须为 1–{limit} 个可显示字符')
    return value.strip()


def _optional_text(value, label, limit=48):
    if value is None or (isinstance(value, str) and not value.strip()):
        return ''
    return _note_text(value, label, limit)


def _read_window(value):
    if value is None:
        return None
    row = record(value, '观察窗')
    start = integer(row.get('start'), '观察窗开始', 0, 10_079)
    end = integer(row.get('end'), '观察窗结束', start + 1, 10_080)
    return {'start': start, 'end': end}


def read_notebook(payload):
    """校验并规范化探针笔记；返回纯数据字典，可供校准引擎与 HTTP 层共用。"""
    row = record(payload, '探针笔记')
    if type(row.get('version')) is not int or row['version'] != 1:
        raise InputError('探针笔记规约版本必须为 1')
    name = text(row.get('name', '合成探针校准笔记'), '笔记名称')
    day = code(row['day'], '笔记日期') if row.get('day') is not None else ''
    window = _read_window(row.get('window'))

    span_rows = entries(row.get('spans'), '线路先验', MAX_SPANS)
    spans = []
    for item in span_rows:
        record(item, '线路先验')
        ident = code(item.get('id'), '线路 ID')
        prior = _interval(item.get('range'), f'线路 {ident} 先验区间')
        nominal = item.get('delay')
        delay = None if nominal is None else int(_finite_number(nominal, f'线路 {ident} 标称时延', 1, 60_000))
        spans.append({'id': ident, 'name': _note_text(item.get('name', ident), f'线路 {ident} 名称', 72),
                      'delay': delay, 'range': prior})
    unique(spans, '探针笔记线路')
    spans = sorted(spans, key=lambda item: item['id'])
    span_ids = {item['id'] for item in spans}

    available = list(span_ids)
    if row.get('available') is not None:
        raw = entries(row.get('available'), '当天可用线路', MAX_SPANS)
        available = []
        for value in raw:
            ident = code(value, '可用线路 ID')
            if ident not in span_ids:
                raise InputError(f'当天可用线路引用了未登记线路 {ident}')
            available.append(ident)
        unique([{'id': ident} for ident in available], '当天可用线路')

    orders = []
    for item in entries(row.get('maintenance', []), '维护窗口', MAX_ORDERS):
        record(item, '维护窗口')
        ident = code(item.get('id'), '维护作业 ID')
        span = code(item.get('span'), '维护线路')
        if span not in span_ids:
            raise InputError(f'维护作业 {ident} 引用了未登记线路 {span}')
        start = integer(item.get('start'), f'作业 {ident} 开始', 0, 10_079)
        end = integer(item.get('end'), f'作业 {ident} 结束', start + 1, 10_080)
        cap = integer(item.get('cap'), f'作业 {ident} 限额', 0, 100_000)
        orders.append({'id': ident, 'name': _note_text(item.get('name', ident), f'作业 {ident} 名称', 72),
                       'span': span, 'start': start, 'end': end, 'cap': cap})
    unique(orders, '维护作业')

    path_rows = entries(row.get('paths'), '候选路径', MAX_PATHS)
    paths = []
    for item in path_rows:
        record(item, '候选路径')
        ident = code(item.get('id'), '路径 ID')
        path_spans = [code(value, f'路径 {ident} 线路') for value in
                      entries(item.get('spans'), f'路径 {ident} 线路序列', 63)]
        if not path_spans:
            raise InputError(f'候选路径 {ident} 至少包含一条线路')
        for span in path_spans:
            if span not in span_ids:
                raise InputError(f'路径 {ident} 引用了未登记线路 {span}')
        if len(set(path_spans)) != len(path_spans):
            raise InputError(f'候选路径 {ident} 包含重复线路，不是简单路径')
        paths.append({'id': ident, 'name': _note_text(item.get('name', ident), f'路径 {ident} 名称', 72),
                      'spans': path_spans})
    unique(paths, '候选路径')
    path_ids = {item['id'] for item in paths}

    observations = []
    for item in entries(row.get('observations'), '端到端观测', MAX_OBSERVATIONS):
        record(item, '端到端观测')
        ident = code(item.get('id'), '观测 ID')
        group = _optional_text(item.get('group'), f'观测 {ident} 分组', 48)
        at = item.get('at')
        if at is not None:
            at = integer(at, f'观测 {ident} 时刻', 0, 10_080)
        if item.get('low') is not None or item.get('high') is not None:
            low = _finite_number(item.get('low'), f'观测 {ident} 区间下限')
            high = _finite_number(item.get('high'), f'观测 {ident} 区间上限')
            if high <= 0 or low > high + 1e-9:
                raise InputError(f'观测 {ident} 的误差区间无效')
            interval = [round(low, 6), round(high, 6)]
            measured = round((low + high) / 2, 6)
            error = round((high - low) / 2, 6)
        else:
            measured = _finite_number(item.get('measured'), f'观测 {ident} 测量值', -60_000, 60_000)
            error = _finite_number(item.get('error', 0), f'观测 {ident} 误差半宽', 0, 60_000)
            interval = [round(measured - error, 6), round(measured + error, 6)]
        candidates = [code(value, f'观测 {ident} 候选路径') for value in
                     entries(item.get('paths'), f'观测 {ident} 候选路径', MAX_PATHS_PER_OBSERVATION)]
        if not candidates:
            raise InputError(f'观测 {ident} 至少需要一条候选路径')
        for path_id in candidates:
            if path_id not in path_ids:
                raise InputError(f'观测 {ident} 引用了不存在的候选路径 {path_id}')
        if len(set(candidates)) != len(candidates):
            raise InputError(f'观测 {ident} 的候选路径不能重复')
        observations.append({'id': ident, 'group': group, 'at': at,
                              'measured': measured, 'error': error, 'interval': interval,
                              'paths': candidates, 'note': _note_text(item.get('note'), f'观测 {ident} 备注')})
    unique(observations, '端到端观测')

    showcase = []
    for item in entries(row.get('showcase_refinements', []), '示范补测', 8):
        record(item, '示范补测')
        target = code(item.get('path'), '补测路径')
        if target not in path_ids:
            raise InputError(f'示范补测引用了不存在的路径 {target}')
        measured = _finite_number(item.get('measured'), f'补测 {target} 测量值', -60_000, 60_000)
        error = _finite_number(item.get('error', 0.2), f'补测 {target} 误差半宽', 0, 60_000)
        at = item.get('at')
        if at is not None:
            at = integer(at, f'补测 {target} 时刻', 0, 10_080)
        showcase.append({'path': target, 'measured': measured, 'error': error, 'at': at,
                         'label': _note_text(item.get('label', ''), f'补测 {target} 说明', 120)})

    return {'version': 1, 'name': name, 'day': day, 'window': window, 'units': 'ms',
            'available': available, 'maintenance': orders, 'spans': spans, 'paths': paths,
            'observations': observations, 'showcase_refinements': showcase}


def read_refine(value, notebook):
    """解析一次“优先补测试算”请求：在指定路径上追加一条窄区间观测。"""
    if value is None:
        return None
    row = record(value, '补测试算')
    target = code(row.get('path'), '补测路径')
    if target not in {path['id'] for path in notebook['paths']}:
        raise InputError(f'补测路径不在笔记候选路径中：{target}')
    measured = _finite_number(row.get('measured'), '补测测量值', -60_000, 60_000)
    error = _finite_number(row.get('error', 0.2), '补测误差半宽', 0, 60_000)
    at = row.get('at')
    if at is not None:
        at = integer(at, '补测时刻', 0, 10_080)
    return {'path': target, 'measured': measured, 'error': error, 'at': at}
