from .demand import TIERS
from .interval import interval
from .validation import InputError, code, entries, integer, record, reference, text, unique


def _read_path(value, label, spans, source, target):
    """A protection route is a continuous, loopless directed chain ending at target."""
    path = [reference(span, label, spans) for span in entries(value, label, 63)]
    if not path:
        raise InputError(f"{label} 至少需要一条线路")
    site = source
    visited = {site}
    for span_id in path:
        edge = spans[span_id]
        if edge['source'] != site or edge['target'] in visited:
            raise InputError(f"{label} 在 {span_id} 不连续或发生回环")
        site = edge['target']
        visited.add(site)
    if site != target:
        raise InputError(f"{label} 没有到达目的站")
    return path


def read_protections(value, snapshot):
    row = record(value, '双路容量申请单')
    window = interval(record(row.get('window'), '观察期'), '观察期')
    minute = integer(row.get('minute'), '核算分钟', window['start'], window['end'] - 1)
    spans = {edge['id']: edge for edge in snapshot['spans']}
    sites = {site['id'] for site in snapshot['sites']}
    applications = []
    for item in entries(row.get('applications'), '双路申请', 80):
        record(item, '双路申请')
        ident = code(item.get('id'), '申请 ID')
        source = reference(item.get('source'), '申请源站', sites)
        target = reference(item.get('target'), '申请目的站', sites)
        if source == target:
            raise InputError(f"申请 {ident} 源站与目的站必须不同")
        tier = item.get('tier')
        if tier not in TIERS:
            raise InputError(f"申请 {ident} 需要有效的业务等级")
        primary = _read_path(item.get('primary'), f"申请 {ident} 主路", spans, source, target)
        backup = _read_path(item.get('backup'), f"申请 {ident} 备用路", spans, source, target)
        if primary == backup:
            raise InputError(f"申请 {ident} 主路与备用路必须是不同线路序列")
        shared = sorted(set(primary) & set(backup))
        rate = integer(item.get('rate'), '申请速率', 1, 100_000)
        limit = integer(item.get('limit'), '时延上限', 1, 60_000)
        applications.append({
            'id': ident, 'name': text(item.get('name', ident), '申请名称'),
            'source': source, 'target': target, 'tier': tier, 'rate': rate, 'limit': limit,
            'primary': primary, 'backup': backup,
            **interval(item, f'申请 {ident}', (window['start'], window['end'])),
        })
    unique(applications, '双路申请')
    return {
        'name': text(row.get('name'), '申请单名称'), 'window': window, 'minute': minute,
        'applications': sorted(
            applications,
            key=lambda item: (TIERS.index(item['tier']), item['id'])),
    }
