from .validation import InputError, entries, record, reference


def read_bindings(value, demands, spans):
    bindings = {}
    for row in entries(value, '固定路径', 80):
        record(row, '固定路径')
        ident = reference(row.get('demand'), '绑定需求', demands)
        if ident in bindings:
            raise InputError(f"同一需求只能绑定一次：{ident}")
        path = [reference(span, '绑定线路', spans) for span in entries(row.get('path'), '路径', 63)]
        site = demands[ident]['source']
        visited = {site}
        for span_id in path:
            edge = spans[span_id]
            if edge['source'] != site or edge['target'] in visited:
                raise InputError(f"固定路径 {ident} 在 {span_id} 不连续或发生回环")
            site = edge['target']
            visited.add(site)
        if site != demands[ident]['target']:
            raise InputError(f"固定路径 {ident} 没有到达目的站")
        bindings[ident] = path
    return [{'demand': ident, 'path': path} for ident, path in sorted(bindings.items())]
