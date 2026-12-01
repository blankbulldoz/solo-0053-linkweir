"""增容提案选案的确定性回归测试（仅标准库）。

运行：python3 -m unittest discover -s tests -v
核心断言对应任务要求：
- 两条串联线路各自增容完全无效、同时增容才有收益；
- 一条容量更宽但延迟不合格的路线作为对照；
- 所有组合沿用原检修限额与需求排序重跑；
- 同效前沿给出费用/改道权衡；复核可独立复算；
- 采购价位跳变标出需要扩大候选搜索的线路。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from linkweir.domain.plan import read_plan  # noqa: E402
from linkweir.domain.proposal import read_proposal  # noqa: E402
from linkweir.domain.snapshot import read_snapshot  # noqa: E402
from linkweir.engine.expansion import analyze, verify_selection  # noqa: E402

LAB = json.loads((ROOT / 'examples' / 'expansion-lab.json').read_text(encoding='utf-8'))


class ExpansionLabTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = read_snapshot(LAB['snapshot'])
        cls.plan = read_plan(LAB['plan'], cls.snapshot)
        cls.proposal = read_proposal(LAB['expansion'], cls.snapshot)
        cls.result = analyze(cls.snapshot, cls.plan, cls.proposal)

    def test_input_shape_within_bounds(self):
        candidates = self.proposal['candidates']
        self.assertTrue(3 <= len(candidates) <= 8)
        self.assertEqual(len({c['span'] for c in candidates}), len(candidates))

    def test_baseline_gold_blocked(self):
        self.assertEqual(self.result['baseline']['gold_blocked_minutes'], 180)
        self.assertEqual(self.result['basis']['demand_order'], ['gold-joint', 'silver-north'])
        self.assertEqual([o['id'] for o in self.result['basis']['maintenance_orders']], ['wo-wide'])
        self.assertEqual(self.result['basis']['slice_count'], 5)

    def test_series_complementarity_single_upgrades_are_zero(self):
        solo = {(row['span'], row['tier']): row for row in self.result['solo_effects']}
        for span_id in ('jp-w', 'jp-e'):
            candidate = next(c for c in self.proposal['candidates'] if c['span'] == span_id)
            for tier in candidate['tiers']:
                row = solo[(span_id, tier['id'])]
                self.assertEqual(row['gold_blocked_minutes'], 180, f'{span_id}/{tier["id"]}')
                self.assertEqual(row['benefit_minutes'], 0)

    def test_joint_upgrade_clears_gold_blocking(self):
        self.assertEqual(self.result['best_gold_minutes'], 0)
        self.assertEqual(self.result['gold_improvement_minutes'], 180)
        recommended = self.result['recommended']
        self.assertEqual(recommended['selection'], {'jp-w': 'jw-100', 'jp-e': 'je-100'})
        self.assertEqual(recommended['cost'], 24000)

    def test_latency_failing_wide_route_is_control(self):
        audit = {a['demand']: a for a in self.result['route_audit']}
        wide = audit['gold-joint']['latency_ineligible_route']
        self.assertEqual(wide, {'delay': 21, 'limit': 20, 'excess': 1,
                               'path': ['wr-a', 'wr-b', 'wr-c']})
        solo = {(row['span'], row['tier']): row for row in self.result['solo_effects']}
        for span_id in ('wr-a', 'wr-b', 'wr-c'):
            candidate = next(c for c in self.proposal['candidates'] if c['span'] == span_id)
            for tier in candidate['tiers']:
                self.assertEqual(solo[(span_id, tier['id'])]['benefit_minutes'], 0)

    def test_tradeoff_frontier_cost_vs_reroute(self):
        frontier = self.result['tradeoff_frontier']
        self.assertEqual([(o['cost'], o['reroute_minutes']) for o in frontier],
                         [(24000, 80), (60000, 0)])
        for option in frontier:
            self.assertLessEqual(option['cost'], self.proposal['budget'])

    def test_verify_matches_reported_values(self):
        for option in self.result['tradeoff_frontier']:
            verified = verify_selection(
                self.snapshot, self.plan, self.proposal, option['selection'],
                reported={'cost': option['cost'],
                          'gold_blocked_minutes': option['gold_blocked_minutes'],
                          'reroute_minutes': option['reroute_minutes']})
            self.assertTrue(verified['verified'])
            self.assertTrue(verified['reported_check']['matches'])
            self.assertEqual(verified['metrics']['gold_blocked_minutes'], 0)
            self.assertEqual(verified['input_digest'], self.result['input_digest'])

    def test_price_jumps_flag_series_cliffs_not_wide(self):
        jumps = self.result['price_jumps']
        expandable = {(j['span'], j['to_tier']['id']): j for j in jumps
                      if j['recommend_expand_search']}
        self.assertIn(('jp-w', 'jw-140'), expandable)
        self.assertIn(('jp-e', 'je-140'), expandable)
        for key, jump in expandable.items():
            self.assertGreaterEqual(jump['jump_ratio'], 1.8)
            self.assertTrue(jump['joint_required'])
            self.assertIn('capacity', jump['suggested_tier'])
        self.assertTrue(all(not j['recommend_expand_search']
                            for j in jumps if j['span'].startswith('wr')))
        self.assertTrue(self.result['search_expansion_required'])

    def test_invalid_proposals_rejected(self):
        from linkweir.domain.validation import InputError
        with self.assertRaises(InputError):
            read_proposal({'budget': 1, 'candidates': self.proposal['candidates'][:2]}, self.snapshot)
        with self.assertRaises(InputError):
            read_proposal({'budget': 1, 'candidates': [
                {'span': 'ghost', 'tiers': [{'id': 't', 'capacity': 10, 'cost': 1}]}]
                + self.proposal['candidates'][1:3]}, self.snapshot)


if __name__ == '__main__':
    unittest.main(verbosity=2)
