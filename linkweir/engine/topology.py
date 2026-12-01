from collections import defaultdict


class Topology:
    def __init__(self, snapshot, leases=()):
        self.spans = {edge['id']: edge for edge in snapshot['spans']}
        self.adjacency = defaultdict(list)
        self.risks = defaultdict(list)
        self.lease_ids = {lease['id'] for lease in leases}
        self._ingest(self.spans.values())
        for lease in leases:
            edge = self._lease_edge(lease)
            self.spans[lease['id']] = edge
            self._ingest([edge])

    def _ingest(self, edges):
        for edge in edges:
            self.adjacency[edge['source']].append(edge)
            for risk in edge['risks']:
                self.risks[risk].append(edge['id'])

    @staticmethod
    def _lease_edge(lease):
        return {
            'id': lease['id'], 'source': lease['source'], 'target': lease['target'],
            'capacity': lease['capacity'], 'delay': lease['delay'],
            'risks': sorted(lease['risks']), 'lease': lease['id'],
        }
