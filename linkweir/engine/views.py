"""值班视角：同组合格对如何排序。两种视角在时延分布不同的组上会给出不同选择。"""


class TotalLatencyView:
    """按两程总延迟优先，其次较差一程、跳数、组 ID。"""

    key = 'total_latency'
    label = '两程总延迟优先'

    def score(self, candidate):
        return (candidate['total_delay'], candidate['worst_delay'],
                candidate['hops'], candidate['corridor'])

    def ordering(self, candidates):
        return sorted(candidates, key=self.score)


class WorstLegView:
    """按较差一程（两程延迟的最大值）优先，其次总延迟、跳数、组 ID。"""

    key = 'worst_leg'
    label = '较差一程优先'

    def score(self, candidate):
        return (candidate['worst_delay'], candidate['total_delay'],
                candidate['hops'], candidate['corridor'])

    def ordering(self, candidates):
        return sorted(candidates, key=self.score)


VIEWS = {view.key: view for view in (TotalLatencyView(), WorstLegView())}
