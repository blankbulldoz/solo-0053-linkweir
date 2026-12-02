from .validation import InputError, entries, integer, record, reference

WAIT_LIMIT = 12
MAX_STEPS = 12


def read_placement(value, snapshot, plan):
    """Read a locked maintenance chain and the minutes its first step may start."""
    row = record(value, '开工候选请求')
    window = plan['window']
    horizon = window['end'] - window['start']
    spans = {edge['id']: edge for edge in snapshot['spans']}
    steps = []
    for item in entries(row.get('steps'), '候选作业', MAX_STEPS):
        entry = record(item, '候选作业')
        span = reference(entry.get('span'), '候选线路', spans)
        steps.append({
            'span': span,
            'cap': integer(entry.get('cap'), '候选限额', 0, spans[span]['capacity']),
            'minutes': integer(entry.get('minutes'), '作业长度', 1, horizon),
        })
    if not steps:
        raise InputError('候选作业至少需要一步')
    gaps = [integer(gap, '作业空档', 0, horizon)
            for gap in entries(row.get('gaps', []), '作业空档', MAX_STEPS - 1)]
    if len(gaps) != len(steps) - 1:
        raise InputError('作业空档数量必须比作业步数少一')
    length = sum(step['minutes'] for step in steps) + sum(gaps)
    latest = window['end'] - length
    if latest < window['start']:
        raise InputError('候选作业链超出观察期')
    bounds = record(row.get('range') or {'start': window['start'], 'end': latest}, '可选起点')
    low = integer(bounds.get('start'), '起点下限', window['start'], latest)
    high = integer(bounds.get('end'), '起点上限', low, latest)
    offset = 0
    for index, step in enumerate(steps):
        step['offset'] = offset
        offset += step['minutes'] + (gaps[index] if index < len(gaps) else 0)
    return {'steps': steps, 'gaps': gaps, 'length': length,
            'range': {'start': low, 'end': high}, 'wait': WAIT_LIMIT}
