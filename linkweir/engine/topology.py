from collections import defaultdict


class Topology:
    def __init__(self, snapshot):
        self.spans = {edge['id']: edge for edge in snapshot['spans']}
        self.adjacency = defaultdict(list)
        self.risks = defaultdict(list)
        for edge in self.spans.values():
            self.adjacency[edge['source']].append(edge)
            for risk in edge['risks']:
                self.risks[risk].append(edge['id'])
