from .bindings import read_bindings
from .interval import interval
from .leases import read_leases
from .validation import record, text
from .maintenance import read_orders


def read_plan(value, snapshot):
    row = record(value, '草案')
    window = interval(record(row.get('window'), '观察期'), '观察期')
    spans = {edge['id']: edge for edge in snapshot['spans']}
    demands = {demand['id']: demand for demand in snapshot['demands']}
    sites = {site['id']: site for site in snapshot['sites']}
    bounds = (window['start'], window['end'])
    leases = read_leases(row.get('leases', []), sites, spans, bounds)
    # 固定路径和租线同在一个边身份空间，租线按草案在对应时片生效，校验时一并纳入。
    edge_refs = dict(spans)
    edge_refs.update({lease['id']: lease for lease in leases})
    return {
        'name': text(row.get('name'), '草案名称'), 'window': window,
        'orders': read_orders(row.get('orders', []), spans, bounds),
        'leases': leases,
        'bindings': read_bindings(row.get('bindings', []), demands, edge_refs),
    }
