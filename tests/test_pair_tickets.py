import unittest
from pathlib import Path

from linkweir.domain.corridors import build_return_path, read_corridors
from linkweir.domain.snapshot import read_snapshot
from linkweir.domain.validation import InputError
from linkweir.engine.pairadmission import evaluate_corridor, issue_pair
from linkweir.engine.pairledger import PairLedger
from linkweir.engine.pairsimulation import pair_simulation
from linkweir.engine.topology import Topology
from linkweir.engine.views import TotalLatencyView, WorstLegView
from linkweir.paircli import load_case

CASE = Path(__file__).resolve().parents[1] / 'examples' / 'pair-corridor.json'


def load():
    return load_case(CASE)


class CorridorModelTests(unittest.TestCase):
    def test_segments_must_chain_head_to_tail(self):
        spans = {'a': {'id': 'a', 'source': 'n', 'target': 'e'},
                 'b': {'id': 'b', 'source': 'x', 'target': 'y'}}
        with self.assertRaises(InputError):
            read_corridors([{'id': 'bad', 'segments': ['a', 'b']}], spans)

    def test_explicit_return_segments_must_reverse_same_endpoints(self):
        spans = {'ne': {'id': 'ne', 'source': 'n', 'target': 'e', 'risks': []},
                 'en2': {'id': 'en2', 'source': 'e', 'target': 'n', 'risks': []},
                 'xy': {'id': 'xy', 'source': 'x', 'target': 'y', 'risks': []}}
        with self.assertRaises(InputError):
            read_corridors([{'id': 'bad', 'segments': ['ne'], 'return_segments': ['xy']}], spans)
        corridors = read_corridors(
            [{'id': 'ok', 'segments': ['ne'], 'return_segments': ['en2']}], spans)
        graph = Topology({'spans': list(spans.values())})
        self.assertEqual(build_return_path(graph, corridors[0]), ['en2'])

    def test_return_path_is_reverse_order_over_same_group(self):
        snapshot, _ = load()
        graph = Topology(snapshot)
        ridge = next(c for c in snapshot['corridors'] if c['id'] == 'c1-ridge')
        # 去 ns→se，回程必须逆序：se 的反向 es 在前，ns 的反向 sn 在后
        self.assertEqual(build_return_path(graph, ridge), ['es', 'sn'])


class LedgerTests(unittest.TestCase):
    def test_tentative_reservation_is_invisible_until_commit(self):
        ledger = PairLedger({'a': 100, 'b': 100})
        ledger.reserve('a', 40)
        self.assertEqual(ledger.available('a'), 60)
        self.assertEqual(ledger.remaining['a'], 100)  # 已确认余量未变
        ledger.release([('a', 40)])
        self.assertEqual(ledger.available('a'), 100)
        self.assertEqual(ledger.tentative, {})

    def test_release_returns_full_two_leg_headroom(self):
        ledger = PairLedger({'a': 100, 'b': 100})
        ledger.reserve('a', 30)
        ledger.reserve('b', 25)
        reclaimed = ledger.release([('a', 30), ('b', 25)])
        self.assertEqual(sum(item['rate'] for item in reclaimed), 55)
        self.assertEqual(ledger.available('a'), 100)
        self.assertEqual(ledger.available('b'), 100)

    def test_commit_makes_deduction_visible_to_later_business(self):
        ledger = PairLedger({'a': 100})
        ledger.reserve('a', 60)
        ledger.commit('p1', ['a'], 60)
        self.assertEqual(ledger.remaining['a'], 40)
        self.assertEqual(ledger.tentative, {})


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.candidates = [
            {'corridor': 'balanced', 'total_delay': 24, 'worst_delay': 14, 'hops': 1},
            {'corridor': 'skewed', 'total_delay': 23, 'worst_delay': 20, 'hops': 1},
        ]

    def test_total_latency_prefers_lower_sum(self):
        self.assertEqual(TotalLatencyView().ordering(self.candidates)[0]['corridor'], 'skewed')

    def test_worst_leg_prefers_lower_max_even_when_sum_is_higher(self):
        self.assertEqual(WorstLegView().ordering(self.candidates)[0]['corridor'], 'balanced')


class PairAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.snapshot, self.plan = load()
        self.graph = Topology(self.snapshot)

    def _ledger(self):
        caps = {span['id']: span['capacity'] for span in self.snapshot['spans']}
        caps['ne'] = 65  # 维护限额
        return PairLedger(caps)

    def test_segment_decides_whole_pair_carry(self):
        ledger = self._ledger()
        demand = next(d for d in self.snapshot['pair_demands'] if d['id'] == 'r1-rollback')
        direct = next(c for c in self.snapshot['corridors'] if c['id'] == 'c0-direct')
        candidate, reservations = evaluate_corridor(self.graph, ledger, demand, direct)
        self.assertFalse(candidate['feasible'])
        self.assertEqual(reservations, [])  # 任一段不足则整组不预留
        check = candidate['checks'][0]
        self.assertFalse(check['carried'])
        self.assertFalse(check['out_ok'])

    def test_failed_pair_reclaims_both_legs(self):
        ledger = self._ledger()
        demand = next(d for d in self.snapshot['pair_demands'] if d['id'] == 'r1-rollback')
        ticket, chosen = issue_pair(self.graph, ledger, demand, self.snapshot['corridors'],
                                    'c0-direct', TotalLatencyView())
        self.assertEqual(ticket['status'], 'blocked')
        self.assertIsNone(chosen)
        # c2 曾为两程各预留 70，共 280，全部归还；账本回到维护后初始余量
        self.assertEqual(sum(item['rate'] for item in ticket['reclaimed']), 280)
        self.assertEqual(ledger.tentative, {})
        for ident, cap in ledger.capacity.items():
            self.assertEqual(ledger.remaining[ident], cap)

    def test_routed_pair_commits_both_directions_atomically(self):
        ledger = self._ledger()
        demand = next(d for d in self.snapshot['pair_demands'] if d['id'] == 't1-pair')
        ticket, chosen = issue_pair(self.graph, ledger, demand, self.snapshot['corridors'],
                                    None, WorstLegView())
        self.assertEqual(ticket['status'], 'routed')
        self.assertEqual(chosen['corridor'], 'c0-direct')
        self.assertEqual(ledger.remaining['ne'], 5)   # 65 - 60
        self.assertEqual(ledger.remaining['en'], 40)  # 100 - 60
        self.assertEqual(ledger.tentative, {})


class SimulationReportTests(unittest.TestCase):
    def test_two_views_select_different_eligible_pairs(self):
        snapshot, plan = load()
        total = pair_simulation(snapshot, plan, 'total_latency')
        worst = pair_simulation(snapshot, plan, 'worst_leg')
        pick = lambda result: next(t for t in result['slices'][0]['tickets']
                                   if t['id'] == 't1-pair')['corridor']
        self.assertEqual(pick(total), 'c1-ridge')
        self.assertEqual(pick(worst), 'c0-direct')

    def test_later_oneway_sees_post_pair_deduction(self):
        snapshot, plan = load()
        total = pair_simulation(snapshot, plan, 'total_latency')
        ticket = next(t for t in total['slices'][0]['tickets'] if t['id'] == 't2-oneway')
        # ne 被维护限到 65、成对票未走 ne，仍剩 65；直连 ne 延迟 12 最短
        self.assertEqual(ticket['path'], ['ne'])
        worst = pair_simulation(snapshot, plan, 'worst_leg')
        ticket = next(t for t in worst['slices'][0]['tickets'] if t['id'] == 't2-oneway')
        # 较差一程视角下成对票占用 ne 60，仅剩 5，50Mbps 单向票被迫改走另一组
        self.assertEqual(ticket['path'], ['ns', 'se'])

    def test_reports_keep_remaining_capacity_per_span(self):
        snapshot, plan = load()
        for view in ('total_latency', 'worst_leg'):
            result = pair_simulation(snapshot, plan, view)
            links = result['slices'][0]['links']
            for row in links.values():
                self.assertEqual(row['cap'] - row['used'], row['remaining'])
            # 回滚票涉及的苇汊组四段最终必须完全空闲
            for ident in ('nm', 'me', 'em', 'mn'):
                self.assertEqual(links[ident]['used'], 0)

    def test_snapshot_rejects_pair_demand_without_corridor(self):
        snapshot, _ = load()
        broken = {'version': 1, 'name': 'x', 'sites': snapshot['sites'],
                  'spans': snapshot['spans'], 'corridors': [],
                  'demands': [], 'pair_demands': snapshot['pair_demands']}
        with self.assertRaises(InputError):
            read_snapshot(broken)


if __name__ == '__main__':
    unittest.main()
