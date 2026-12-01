"""规模化演练夹具：至少 40 个大多不相交的物理风险组。

拓扑是一条 46 站的有向链：

- ``seg-00 .. seg-44``：45 个互斥的单线段风险组，每组只拥有一条主干
  ``trunk-i``（彼此不相交，是“至少 40 个大多不相交组”的主体）；
- ``alt-ring``：45 条同端点平行绕行线 ``bypass-i`` 共享的一个组，
  演示平行替代与共享风险；
- ``cross-alpha/beta/gamma``：3 个跨接捷径组，各与一个 ``seg-i`` 共享主干，
  模拟真实登记里少量跨组重叠（因此整体是“大多不相交”而非完全无交集）。

需求包含 6 条贯穿全链的金级长途流和 45 条逐段本地流，时间窗错开，
使批量重放包含多个切片，可在组内切片边界演示中途取消。
"""


def build_scale_snapshot(segments=45, window_end=300):
    if segments < 40:
        raise ValueError('规模化夹具需要至少 40 个段组')
    sites = [{'id': f's{i:02d}', 'name': f'链站{i:02d}',
              'x': 4 + (i * 92 // segments), 'y': 49 + (i % 5) * 6}
             for i in range(segments + 1)]
    spans = []
    for i in range(segments):
        tag = f'{i:02d}'
        trunk_risks = [f'seg-{tag}']
        if i == 5:
            trunk_risks.append('cross-alpha')
        if i == 17:
            trunk_risks.append('cross-beta')
        if i == 31:
            trunk_risks.append('cross-gamma')
        spans.append({
            'id': f'trunk-{tag}', 'source': f's{i:02d}', 'target': f's{i + 1:02d}',
            'capacity': 120, 'delay': 2 + (i % 4), 'risks': trunk_risks,
        })
        spans.append({
            'id': f'bypass-{tag}', 'source': f's{i:02d}', 'target': f's{i + 1:02d}',
            'capacity': 80, 'delay': 9 + (i % 3), 'risks': ['alt-ring'],
        })
    # 三条跨接捷径，各自形成一个与段组重叠的风险组。
    for suffix, start, target, group in (
            ('a', 5, 10, 'cross-alpha'),
            ('b', 17, 22, 'cross-beta'),
            ('c', 31, 36, 'cross-gamma')):
        spans.append({
            'id': f'x-{suffix}', 'source': f's{start:02d}', 'target': f's{target:02d}',
            'capacity': 70, 'delay': 7, 'risks': [group],
        })

    demands = []
    long_rates = (24, 20, 16, 12, 10, 8)
    for k, rate in enumerate(long_rates):
        demands.append({
            'id': f'long-{k}', 'name': f'长途贯穿{k + 1}', 'source': 's00',
            'target': f's{segments:02d}', 'tier': 'gold', 'rate': rate,
            'limit': 260, 'start': 0, 'end': window_end,
        })
    for i in range(segments):
        start = (i % 9) * 20          # 9 个错开的生效时刻
        end = min(start + 100, window_end)
        demands.append({
            'id': f'loc-{i:02d}', 'name': f'逐段本地{i:02d}',
            'source': f's{i:02d}', 'target': f's{i + 1:02d}',
            'tier': 'bulk', 'rate': 18, 'limit': 14, 'start': start, 'end': end,
        })
    return {'version': 1, 'name': f'四十余风险组链网({segments}段)',
            'sites': sites, 'spans': spans, 'demands': demands}


SCALE_WINDOW = {'start': 0, 'end': 300}

# 约定的中途取消目标组与其切片序号（进度回调在该组第 3 个切片前取消）。
CANCEL_TARGET_GROUP = 'seg-20'
CANCEL_AT_SEGMENT = 2
