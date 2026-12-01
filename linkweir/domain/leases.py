from .interval import interval
from .validation import InputError, code, entries, integer, record, reference, text, unique


def read_leases(value, sites, spans, bounds):
    leases = []
    occupied = set(spans)
    for row in entries(value, '短租中继', 48):
        record(row, '短租中继')
        ident = code(row.get('id'), '租线 ID')
        if ident in occupied:
            raise InputError(f'租线 ID 不能与既有线路重复：{ident}')
        occupied.add(ident)
        source = reference(row.get('source'), '租线源站', sites)
        target = reference(row.get('target'), '租线目的站', sites)
        if source == target:
            raise InputError('短租中继不能连接同一站点')
        risks = {code(risk, '租线风险组') for risk in entries(row.get('risks', []), '风险组', 8)}
        leases.append({
            'id': ident, 'name': text(row.get('name', ident), '租线名称'),
            'source': source, 'target': target,
            'capacity': integer(row.get('capacity'), '租线容量', 1, 100_000),
            'delay': integer(row.get('delay'), '租线时延', 1, 60_000),
            'risks': sorted(risks),
            **interval(row, f'租线 {ident}', bounds),
        })
    unique(leases, '短租中继')
    return sorted(leases, key=lambda row: (row['start'], row['end'], row['id']))
