from .interval import interval
from .validation import code, entries, integer, record, reference, text, unique


def read_orders(value, spans, bounds):
    orders = []
    for row in entries(value, '检修作业', 48):
        record(row, '检修作业')
        ident = code(row.get('id'), '作业 ID')
        span = reference(row.get('span'), '检修线路', spans)
        orders.append({
            'id': ident, 'name': text(row.get('name', ident), '作业名称'), 'span': span,
            'cap': integer(row.get('cap'), '检修限额', 0, spans[span]['capacity']),
            **interval(row, f'作业 {ident}', bounds),
        })
    unique(orders, '检修作业')
    return sorted(orders, key=lambda row: (row['start'], row['end'], row['id']))
