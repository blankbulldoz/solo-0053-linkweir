from .validation import InputError, entries, record, reference


def _validate_path(path, demands, ident, spans):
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


def read_bindings(value, demands, spans):
    bindings = {}
    for row in entries(value, '固定路径', 80):
        record(row, '固定路径')
        ident = reference(row.get('demand'), '绑定需求', demands)
        if ident in bindings:
            raise InputError(f"同一需求只能绑定一次：{ident}")
        raw = entries(row.get('path'), '路径', 63)
        is_split = demands[ident].get('kind') == 'split'
        if is_split:
            legs = entries(raw, '双路径绑定', 2)
            if len(legs) != 2:
                raise InputError(f"双路径需求 {ident} 的固定绑定需要恰好两条线路序列")
            paths = []
            for leg in legs:
                path = [reference(span, '绑定线路', spans) for span in entries(leg, '路径', 63)]
                _validate_path(path, demands, ident, spans)
                paths.append(path)
            if paths[0] == paths[1]:
                raise InputError(f"双路径需求 {ident} 的两条固定路径必须不同")
            bindings[ident] = paths
        else:
            path = [reference(span, '绑定线路', spans) for span in raw]
            _validate_path(path, demands, ident, spans)
            bindings[ident] = path
    return [{'demand': ident, 'path': path} for ident, path in sorted(bindings.items())]
