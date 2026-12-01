"""撤单试算引擎的标准库回归测试。

运行：python3 -m unittest discover -s tests -v
"""
import copy
import itertools
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from linkweir.domain.plan import read_plan
from linkweir.domain.snapshot import read_snapshot
from linkweir.engine.withdraw import evaluate_set, withdraw_trial

EXAMPLES = ROOT / 'examples'


def load_example(name):
    data = json.loads((EXAMPLES / name).read_bytes())
    snapshot = read_snapshot(copy.deepcopy(data['snapshot']))
    plan = read_plan(copy.deepcopy(data['plan']), snapshot)
    return data, snapshot, plan


def brute_force_min_sets(snapshot, plan, begin, target_id, active_ids):
    """对全部在场作业做完整子集枚举，作为剪枝结论的独立基准。"""
    from linkweir.engine.withdraw import evaluate_withdrawals, target_ticket

    successes = []
    for size in range(0, len(active_ids) + 1):
        for combo in itertools.combinations(active_ids, size):
            result = evaluate_withdrawals(snapshot, plan, begin, begin + 1, combo)
            ticket = target_ticket(result, target_id)
            if ticket and ticket['status'] == 'routed':
                successes.append(frozenset(combo))
    if not successes:
        return None, []
    k = min(len(w) for w in successes)
    return k, sorted((tuple(sorted(w)) for w in successes if len(w) == k))


class WithdrawTrialCraftedCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.snapshot, cls.plan = load_example('strait-withdraw.json')
        cls.begin = 55
        cls.target = 'shore-sync'
        cls.report = withdraw_trial(cls.snapshot, cls.plan, cls.begin, cls.target)

    def test_minimum_and_all_sets(self):
        report = self.report
        self.assertEqual(report['minimum'], 2)
        sets = {frozenset(s['orders']) for s in report['sets']}
        self.assertEqual(sets, {
            frozenset(('wo-east-ei', 'wo-me-spur')),
            frozenset(('wo-east-ei', 'wo-south-mi')),
        })
        for i, set_report in enumerate(report['sets']):
            self.assertTrue(set_report['restored'])
            self.assertEqual(set_report['size'], 2)
            self.assertEqual(set_report['index'], i)

    def test_set_paths_match_cascade_story(self):
        by_orders = {frozenset(s['orders']): s for s in self.report['sets']}
        self.assertEqual(
            by_orders[frozenset(('wo-east-ei', 'wo-south-mi'))]['target']['path'],
            ['mi', 'ie', 'ei'])
        self.assertEqual(
            by_orders[frozenset(('wo-east-ei', 'wo-me-spur'))]['target']['path'],
            ['me', 'ei'])

    def test_pruning_report_and_crosscheck(self):
        prune = self.report['pruning']
        self.assertEqual(prune['candidate_total'], 13)
        self.assertEqual(prune['relevant_count'], 5)
        self.assertEqual(prune['distant_count'], 8)
        self.assertEqual(prune['naive_replays'], 92)
        self.assertEqual(prune['performed_replays'], 16)
        self.assertEqual(prune['saved_replays'], 76)
        self.assertTrue(all(o['span'].startswith('rg') for o in prune['distant_orders']))
        cert = self.report['certification']
        self.assertTrue(cert['match'])
        self.assertEqual(cert['full_replays'], 92)

    def test_fn_a_tight_withdrawal_is_reroute_trap(self):
        trap = next(p for p in self.report['singleton_probes']
                    if p['orders'] == ['wo-fna-tight'])
        self.assertTrue(trap['reroute_trap'])
        self.assertFalse(trap['restored'])
        gold = next(e for e in trap['high_priority_effects'] if e['id'] == 'gold-pulse')
        self.assertEqual(gold['to_path'], ['fn-a', 'ns', 'se', 'ei'])
        self.assertEqual(gold['after_status'], 'routed')

    def test_evaluate_set_matches_trial_trace(self):
        evaluation = evaluate_set(self.snapshot, self.plan, self.begin, self.target,
                                  ['wo-fna-tight'])
        self.assertFalse(evaluation['restored'])
        gold = next(t for t in evaluation['replay']['tickets'] if t['id'] == 'gold-pulse')
        self.assertEqual(gold['path'], ['fn-a', 'ns', 'se', 'ei'])
        good = evaluate_set(self.snapshot, self.plan, self.begin, self.target,
                            ['wo-south-mi', 'wo-east-ei'])
        self.assertTrue(good['restored'])
        self.assertEqual(good['target_after']['path'], ['mi', 'ie', 'ei'])

    def test_full_subset_bruteforce_agrees_with_pruned_search(self):
        active_ids = [o['id'] for o in self.plan['orders']
                      if o['start'] <= self.begin < o['end']]
        self.assertEqual(len(active_ids), 13)
        k, mins = brute_force_min_sets(
            self.snapshot, self.plan, self.begin, self.target, active_ids)
        self.assertEqual(k, self.report['minimum'])
        report_mins = sorted(tuple(sorted(s['orders'])) for s in self.report['sets'])
        self.assertEqual(mins, report_mins)

    def test_whitelist_narrows_candidates(self):
        narrow = withdraw_trial(self.snapshot, self.plan, self.begin, self.target,
                                 ['wo-fna-tight', 'wo-fna-loose'])
        self.assertIsNone(narrow['minimum'])
        self.assertEqual(narrow['sets'], [])
        self.assertEqual(narrow['pruning']['candidate_total'], 2)

    def test_demo_hint_points_at_target_segment(self):
        demo = self.data['withdraw_demo']
        self.assertEqual(demo['segment_start'], 55)
        self.assertEqual(demo['demand_id'], 'shore-sync')


class WithdrawTrialDefaultCase(unittest.TestCase):
    def test_default_strait_single_withdrawal(self):
        _, snapshot, plan = load_example('strait.json')
        report = withdraw_trial(snapshot, plan, 58, 'shore-sync')
        self.assertEqual(report['minimum'], 1)
        self.assertEqual([s['orders'] for s in report['sets']], [['wo-coast']])
        self.assertTrue(report['certification']['match'])


class WithdrawPruningSoundnessSynthetic(unittest.TestCase):
    """远端死支上的作业对所有前置需求闭包外，剪枝必须与全枚举一致。"""

    def _snapshot_plan(self):
        snapshot = {
            'version': 1, 'name': '剪枝 Soundness 小网',
            'sites': [
                {'id': 'a', 'name': 'A', 'x': 10, 'y': 50},
                {'id': 'b', 'name': 'B', 'x': 40, 'y': 50},
                {'id': 'c', 'name': 'C', 'x': 70, 'y': 50},
                {'id': 'x1', 'name': '远支1', 'x': 10, 'y': 90},
                {'id': 'x2', 'name': '远支2', 'x': 30, 'y': 95},
            ],
            'spans': [
                {'id': 'ab', 'source': 'a', 'target': 'b', 'capacity': 100, 'delay': 2, 'risks': []},
                {'id': 'bc', 'source': 'b', 'target': 'c', 'capacity': 100, 'delay': 2, 'risks': []},
                {'id': 'ax', 'source': 'a', 'target': 'x1', 'capacity': 50, 'delay': 9, 'risks': ['remote']},
                {'id': 'xx', 'source': 'x1', 'target': 'x2', 'capacity': 50, 'delay': 9, 'risks': ['remote']},
            ],
            'demands': [
                {'id': 'd-high', 'name': '高等级', 'source': 'a', 'target': 'c', 'tier': 'gold',
                 'rate': 40, 'limit': 10, 'start': 0, 'end': 100},
                {'id': 'd-target', 'name': '目标', 'source': 'a', 'target': 'c', 'tier': 'bulk',
                 'rate': 60, 'limit': 10, 'start': 0, 'end': 100},
            ],
        }
        plan = {
            'name': '小网草案', 'window': {'start': 0, 'end': 100},
            'orders': [
                {'id': 'o-bc', 'name': 'bc 限流', 'span': 'bc', 'start': 0, 'end': 100, 'cap': 50},
                {'id': 'o-ax', 'name': '远支维护1', 'span': 'ax', 'start': 0, 'end': 100, 'cap': 5},
                {'id': 'o-xx', 'name': '远支维护2', 'span': 'xx', 'start': 0, 'end': 100, 'cap': 5},
            ],
            'bindings': [],
        }
        return read_snapshot(snapshot), read_plan(plan, read_snapshot(snapshot))

    def test_distant_orders_pruned_and_answer_exact(self):
        snapshot, plan = self._snapshot_plan()
        report = withdraw_trial(snapshot, plan, 0, 'd-target')
        # 当前：d-high 先以 40 走 ab-bc（bc 有效限额 50，剩 10）；d-target 需 60，bc 不足 → 阻断。
        self.assertEqual(report['target']['current']['status'], 'blocked')
        self.assertEqual(report['minimum'], 1)
        self.assertEqual([s['orders'] for s in report['sets']], [['o-bc']])
        self.assertEqual(report['pruning']['distant_count'], 2)
        self.assertEqual(report['pruning']['saved_replays'], 2)
        active = ['o-bc', 'o-ax', 'o-xx']
        k, mins = brute_force_min_sets(snapshot, plan, 0, 'd-target', active)
        self.assertEqual((k, mins), (1, [('o-bc',)]))


if __name__ == '__main__':
    unittest.main(verbosity=2)
