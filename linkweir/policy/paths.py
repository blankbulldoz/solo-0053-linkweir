"""策略网络上的简单路径枚举与排序。

既有最短路径只返回一条最优边序列；策略预演需要同时列出被规约卡住的候选
路线，因此这里枚举有界数量的无环路径，按时延、跳数、线路 ID 序列排序。
"""


class PolicyGraph:
    def __init__(self, snapshot):
        self.links = {link['id']: link for link in snapshot['links']}
        self.adjacency = {}
        for link in snapshot['links']:
            self.adjacency.setdefault(link['source'], []).append(link)
        for edges in self.adjacency.values():
            edges.sort(key=lambda link: (link['delay'], link['id']))

    def simple_paths(self, source, target, limit_paths=64):
        results = []

        def walk(site, trail, visited, delay):
            if len(results) >= limit_paths:
                return
            if site == target:
                results.append((delay, len(trail), tuple(trail)))
                return
            for link in self.adjacency.get(site, ()):
                nxt = link['target']
                if nxt in visited:
                    continue
                walk(nxt, (*trail, link['id']), visited | {nxt}, delay + link['delay'])

        walk(source, (), {source}, 0)
        results.sort()
        return [(delay, path) for delay, _hops, path in results]
