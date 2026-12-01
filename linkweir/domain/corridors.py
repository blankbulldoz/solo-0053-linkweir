from .validation import InputError, code, entries, record, reference, unique


def read_corridors(value, spans):
    """物理段有序组：去向沿 segments 顺序经过，回程逆序经过同一组物理段。

    可选 return_segments 显式声明回程面（用于同站点对上的平行返向线路）；
    缺省时按站点对自动寻找反向有向线路。
    """
    corridors = []
    for row in entries(value, '通路组', 48):
        record(row, '通路组')
        ident = code(row.get('id'), '通路组 ID')
        leg = entries(row.get('segments'), '通路组物理段', 16)
        segments = [reference(item, '通路组物理段', spans) for item in leg]
        if len(set(segments)) != len(segments):
            raise InputError(f'通路组 {ident} 不能重复经过同一物理段')
        for left, right in zip(segments, segments[1:]):
            if spans[left]['target'] != spans[right]['source']:
                raise InputError(f'通路组 {ident} 的 {left} 与 {right} 必须首尾相接')
        returns = None
        if row.get('return_segments') is not None:
            back = entries(row.get('return_segments'), '通路组回程段', 16)
            returns = [reference(item, '通路组回程段', spans) for item in back]
            if len(returns) != len(segments):
                raise InputError(f'通路组 {ident} 的回程段数量必须与去向段一致')
            for out_span, back_span in zip(segments, returns):
                if (spans[back_span]['source'] != spans[out_span]['target']
                        or spans[back_span]['target'] != spans[out_span]['source']):
                    raise InputError(f'通路组 {ident} 的回程段 {back_span} 必须与 {out_span} 反向同站点对')
        corridors.append({'id': ident, 'segments': segments, 'return_segments': returns,
                          'source': spans[segments[0]]['source'],
                          'target': spans[segments[-1]]['target']})
    unique(corridors, '通路组')
    return sorted(corridors, key=lambda item: item['id'])


def reverse_span_id(topology, span_id):
    """找出同一对站点上的反向有向线路；找不到时返回 None。"""
    edge = topology.spans[span_id]
    for candidate in topology.adjacency.get(edge['target'], ()):
        if candidate['target'] == edge['source']:
            return candidate['id']
    return None


def build_return_path(topology, corridor):
    """回程按相反顺序经过同一组物理段：每段换成同站点对上的反向有向线路。"""
    if corridor.get('return_segments') is not None:
        return list(reversed(corridor['return_segments']))
    path = []
    for span_id in reversed(corridor['segments']):
        reverse = reverse_span_id(topology, span_id)
        if reverse is None:
            return None
        path.append(reverse)
    return path
