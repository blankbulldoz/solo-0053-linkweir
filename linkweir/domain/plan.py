from .bindings import read_bindings
from .growth import read_profiles
from .interval import interval
from .validation import record, text
from .maintenance import read_orders


def read_plan(value, snapshot):
    row = record(value, '草案')
    window = interval(record(row.get('window'), '观察期'), '观察期')
    spans = {edge['id']: edge for edge in snapshot['spans']}
    demands = {demand['id']: demand for demand in snapshot['demands']}
    return {
        'name': text(row.get('name'), '草案名称'), 'window': window,
        'orders': read_orders(row.get('orders', []), spans, (window['start'], window['end'])),
        'bindings': read_bindings(row.get('bindings', []), demands, spans),
        'profiles': read_profiles(row.get('profiles', []), snapshot, window),
    }
