from .validation import InputError, integer

MAX_MINUTE = 10_080


def interval(row, label, bounds=(0, MAX_MINUTE)):
    low, high = bounds
    start = integer(row.get('start'), f'{label} 开始', low, high - 1)
    end = integer(row.get('end'), f'{label} 结束', start + 1, high)
    return {'start': start, 'end': end}


def active(item, minute):
    return item['start'] <= minute < item['end']


def window_contains(window, start):
    if not active(window, start):
        raise InputError("时间点超出观察期")
