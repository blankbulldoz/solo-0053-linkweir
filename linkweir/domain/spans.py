from .validation import InputError, code, entries, integer, record, reference, unique


def read_spans(value, sites):
    spans = []
    for row in entries(value, '线路', 160):
        record(row, '线路')
        source = reference(row.get('source'), '线路源站', sites)
        target = reference(row.get('target'), '线路目的站', sites)
        if source == target:
            raise InputError("线路不能连接同一站点")
        risks = {code(risk, '风险组') for risk in entries(row.get('risks', []), '风险组', 8)}
        spans.append({
            'id': code(row.get('id'), '线路 ID'), 'source': source, 'target': target,
            'capacity': integer(row.get('capacity'), '线路容量', 1, 100_000),
            'delay': integer(row.get('delay'), '线路时延', 1, 60_000), 'risks': sorted(risks),
        })
    unique(spans, '线路')
    return sorted(spans, key=lambda span: span['id'])
