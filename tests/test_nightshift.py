"""夜班后台传输编排（linkweir.nightshift）的可复算测试。

运行：python3 -m unittest discover -s tests -v
全部使用标准库，不依赖第三方包或外部服务。
"""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from linkweir.nightshift import plan_night_shift
from linkweir.domain.validation import InputError
from linkweir.web.server import create_server

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples' / 'nightshift.json'


def load_example():
    return json.loads(EXAMPLE.read_text(encoding='utf-8'))


def tiny_document(*, span_delays=(2, 2), maint=None, delay_limit=20,
                  max_pause=5, volume_mb=22500, es=20, lf=200, tiers=(20, 60),
                  candidate_path=('e1', 'e2'), axis_end=200):
    spans = [
        {'id': 'e1', 'source': 'a', 'target': 'b', 'capacity': 100,
         'delay': span_delays[0], 'risks': []},
        {'id': 'e2', 'source': 'b', 'target': 'z', 'capacity': 100,
         'delay': span_delays[1], 'risks': []},
    ]
    orders = []
    if maint is not None:
        orders.append({'id': 'wo-x', 'name': '长检修', 'span': 'e2',
                       'start': maint[0], 'end': maint[1], 'cap': 0})
    return {
        'version': 1,
        'name': '微型夜班场景',
        'snapshot': {
            'version': 1,
            'name': '微型网',
            'sites': [
                {'id': 'a', 'name': '甲', 'x': 0, 'y': 50},
                {'id': 'b', 'name': '乙', 'x': 50, 'y': 50},
                {'id': 'z', 'name': '丙', 'x': 100, 'y': 50},
            ],
            'spans': spans,
            'demands': [],
        },
        'online_plan': {
            'name': '在线草案',
            'window': {'start': 0, 'end': axis_end},
            'orders': orders,
            'bindings': [],
        },
        'transfer': {
            'id': 't1', 'name': '微型传输', 'source': 'a', 'target': 'z',
            'volume_mb': volume_mb, 'earliest_start': es, 'latest_finish': lf,
            'rate_tiers': list(tiers), 'max_pause_minutes': max_pause,
            'delay_limit_ms': delay_limit,
            'route_candidates': [
                {'id': 'r-main', 'role': 'primary', 'path': list(candidate_path)},
            ],
        },
    }


class ScenarioContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = load_example()
        cls.report = plan_night_shift(cls.doc)

    def test_scenario_is_feasible_with_two_archetypes(self):
        report = self.report
        self.assertTrue(report['feasible'])
        burst = report['plans']['burst']
        spread = report['plans']['spread']
        self.assertIsNotNone(burst)
        self.assertIsNotNone(spread)
        self.assertTrue(burst['validation']['ok'], burst['validation']['violations'])
        self.assertTrue(spread['validation']['ok'], spread['validation']['violations'])

    def test_burst_plan_uses_both_short_gaps_and_backup_across_maintenance(self):
        burst = self.report['plans']['burst']
        self.assertEqual(burst['id'], 'burst-few-windows-full-rate')
        m = burst['metrics']
        self.assertEqual((m['completion_min'], m['run_count']), (158, 4))
        self.assertEqual(m['delivered_units'], 4000)
        runs = burst['runs']
        self.assertEqual([(r['start'], r['end'], r['tier'], r['route_id']) for r in runs], [
            (28, 46, 60, 'route-primary'),    # 第一个短空档跑满
            (46, 135, 20, 'route-backup'),   # 经备用路线跨过 [75,135) 维护
            (135, 152, 60, 'route-primary'),  # 第二个短空档跑满
            (152, 158, 20, 'route-backup'),   # 最后一段落在备用路线
        ])
        # 维护窗口确实夹在两个满档空档之间
        windows60 = next(r for r in self.report['routes'] if r['id'] == 'route-primary')[
            'tier_windows']['60']
        self.assertEqual(windows60, [[28, 46], [135, 152]])
        maintenance = self.doc['online_plan']['orders'][0]
        self.assertEqual((maintenance['span'], maintenance['start'], maintenance['end'],
                          maintenance['cap']), ('p-rg', 75, 135, 0))
        self.assertGreater(maintenance['start'], windows60[0][1])
        self.assertLessEqual(maintenance['end'], windows60[1][0])

    def test_spread_plan_is_single_long_low_speed_connection(self):
        spread = self.report['plans']['spread']
        self.assertEqual(spread['id'], 'spread-more-minutes-low-rate')
        m = spread['metrics']
        self.assertEqual((m['completion_min'], m['run_count'], m['reopen_count']),
                         (228, 1, 0))
        self.assertEqual(m['active_minutes'], 200)
        self.assertEqual([r['tier'] for r in spread['runs']], [20])
        self.assertEqual(spread['runs'][0]['route_id'], 'route-backup')

    def test_objective_recommendation_mapping_and_tradeoff(self):
        rec = self.report['recommendation']
        self.assertEqual(rec['earliest_finish']['plan_id'],
                         'burst-few-windows-full-rate')
        self.assertEqual(rec['fewest_reconnects']['plan_id'],
                         'spread-more-minutes-low-rate')
        burst_m = self.report['plans']['burst']['metrics']
        spread_m = self.report['plans']['spread']['metrics']
        self.assertLess(burst_m['completion_min'], spread_m['completion_min'])
        self.assertLess(spread_m['run_count'], burst_m['run_count'])
        self.assertGreater(spread_m['active_minutes'], burst_m['active_minutes'])

    def test_naive_plans_fail_on_pause_cap_and_latency(self):
        rejected = {p['id']: p for p in self.report['rejected_candidates']}
        self.assertIn('naive-primary-gaps', rejected)
        gap_violations = rejected['naive-primary-gaps']['validation']['violations']
        codes = {v['code'] for v in gap_violations}
        self.assertIn('pause_exceeded', codes)
        self.assertIn('volume_short', codes)
        pause = next(v for v in gap_violations if v['code'] == 'pause_exceeded')
        self.assertEqual((pause['pause_minutes'], pause['limit_minutes']), (89, 10))
        self.assertIn('naive-delay-detour', rejected)
        latency = next(v for v in rejected['naive-delay-detour']['validation']['violations']
                       if v['code'] == 'route_latency')
        self.assertEqual((latency['delay_ms'], latency['limit_ms']), (27, 18))
        bad_route = next(r for r in self.report['routes'] if not r['delay_ok'])
        self.assertEqual(bad_route['path'], ['d-ws', 'd-sk', 'd-kl'])
        self.assertFalse(bad_route['delay_ok'])

    def test_online_status_is_in_same_report(self):
        summary = self.report['online_view']['summary']
        self.assertEqual(summary['minutes'].get('blocked'), 60)
        maintenance_slice = next(s for s in self.report['online_view']['slices']
                                 if s['start'] == 75 and s['end'] == 135)
        self.assertEqual(maintenance_slice['links']['p-rg'],
                         {'cap': 0, 'used': 0, 'orders': ['wo-cross']})
        gold = next(t for t in maintenance_slice['tickets'] if t['id'] == 'ol-p1')
        self.assertEqual((gold['status'], gold['reason']), ('blocked', 'fixed_capacity'))

    def test_link_accounting_respects_cap_for_each_alternative(self):
        for plan_id, rows in self.report['accounting']['link_slices'].items():
            for row in rows:
                self.assertLessEqual(row['combined_peak_mbps'], row['cap_mbps'],
                                     f'{plan_id} {row}')
                self.assertGreaterEqual(row['headroom_after_night_mbps'], 0)

    def test_report_is_json_serialisable_and_bounded(self):
        from linkweir.vault.canonical import encode
        raw = encode(self.report)
        self.assertLess(len(raw), 1_000_000)
        json.loads(raw.decode('ascii'))


class FailureModeTests(unittest.TestCase):
    def test_pause_cap_makes_aggregate_sufficient_plan_infeasible(self):
        # 两个 60Mbps 空档 [30,70) 与 [170,240) 被 100 分钟停用隔开，无备用路线；
        # 总量 36000MB=4800 单位，超过任一单空档（2400/4200）却不超过两者之和
        # （6600），但跨空档暂停 100 > 上限 5，任何排法都不成立。
        doc = tiny_document(maint=(70, 170), max_pause=5, volume_mb=36000,
                            es=30, lf=240, axis_end=240)
        report = plan_night_shift(doc)
        self.assertFalse(report['feasible'])
        self.assertIsNone(report['plans']['burst'])
        self.assertIsNone(report['plans']['spread'])
        rejected_codes = {v['code'] for plan in report['rejected_candidates']
                          for v in plan['validation']['violations']}
        self.assertIn('pause_exceeded', rejected_codes)

    def test_delay_budget_rejects_all_routes(self):
        doc = tiny_document(span_delays=(15, 15), delay_limit=10, max_pause=100,
                            volume_mb=1500, tiers=(20,), es=0, lf=120)
        report = plan_night_shift(doc)
        self.assertFalse(report['feasible'])
        self.assertTrue(all(not route['delay_ok'] for route in report['routes']))
        codes = {v['code'] for plan in report['rejected_candidates']
                 for v in plan['validation']['violations']}
        self.assertIn('route_latency', codes)

    def test_low_tier_bridge_keeps_pause_feasible(self):
        # 同一长检修下存在一条低速率备用路线（e2 主路径停用，另加 q1/q2 并行路径）。
        # 总量 12000MB=1600 单位，最低档 20Mbps 需要连续 80 分钟，必须跨过
        # [60,140) 检修，只有备用组合能以 1 个连接段完成。
        doc = tiny_document(maint=(60, 140), max_pause=10, volume_mb=12000,
                            tiers=(20, 60), es=20, lf=200)
        doc['snapshot']['spans'].extend([
            {'id': 'q1', 'source': 'a', 'target': 'b', 'capacity': 40, 'delay': 6, 'risks': []},
            {'id': 'q2', 'source': 'b', 'target': 'z', 'capacity': 40, 'delay': 6, 'risks': []},
        ])
        doc['transfer']['route_candidates'].append(
            {'id': 'r-backup', 'role': 'backup', 'path': ['q1', 'q2']})
        report = plan_night_shift(doc)
        self.assertTrue(report['feasible'])
        spread = report['plans']['spread']
        self.assertTrue(spread['validation']['ok'], spread['validation']['violations'])
        # 低速备用路线可一路跨过检修，最少段方案应为 1 段且落在备用路线。
        self.assertEqual(spread['metrics']['run_count'], 1)
        self.assertEqual(spread['runs'][0]['route_id'], 'r-backup')
        self.assertEqual((spread['runs'][0]['start'], spread['runs'][0]['end']), (20, 100))


class SchemaValidationTests(unittest.TestCase):
    def test_valid_example_passes_reader(self):
        from linkweir.nightshift import read_nightshift
        doc = read_nightshift(load_example())
        self.assertEqual(doc['transfer']['required_units'], 4000)

    def test_bad_documents_rejected(self):
        base = tiny_document()
        with self.assertRaises(InputError):
            plan_night_shift({})
        bad_tiers = json.loads(json.dumps(base))
        bad_tiers['transfer']['rate_tiers'] = []
        with self.assertRaises(InputError):
            plan_night_shift(bad_tiers)
        bad_window = json.loads(json.dumps(base))
        bad_window['transfer']['earliest_start'] = 200
        with self.assertRaises(InputError):
            plan_night_shift(bad_window)
        bad_path = json.loads(json.dumps(base))
        bad_path['transfer']['route_candidates'][0]['path'] = ['nope']
        with self.assertRaises(InputError):
            plan_night_shift(bad_path)
        bad_volume = json.loads(json.dumps(base))
        del bad_volume['transfer']['volume_mb']
        with self.assertRaises(InputError):
            plan_night_shift(bad_volume)


class HttpAndCliTests(unittest.TestCase):
    def test_http_endpoints(self):
        server = create_server('127.0.0.1', 0, object(), quiet=True)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02},
                                 daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{server.server_port}/api/nightshift'
            page_base = f'http://127.0.0.1:{server.server_port}'
            with urlopen(page_base + '/night.html', timeout=5) as response:
                page = response.read().decode('utf-8')
            self.assertIn('夜班后台传输编排', page)
            for asset in ('/static/night.js', '/static/night.css'):
                with urlopen(page_base + asset, timeout=5) as response:
                    self.assertEqual(response.status, 200)
            with urlopen(base + '/example', timeout=5) as response:
                example = json.load(response)
            self.assertEqual(example['transfer']['id'], 'night-batch-01')
            body = json.dumps(example).encode()
            request = Request(base + '/plan', data=body,
                              headers={'Content-Type': 'application/json'})
            with urlopen(request, timeout=10) as response:
                report = json.load(response)
            self.assertTrue(report['feasible'])
            self.assertEqual(report['plans']['burst']['metrics']['completion_min'], 158)
            bad = Request(base + '/plan', data=b'{"version": 1}',
                          headers={'Content-Type': 'application/json'})
            try:
                urlopen(bad, timeout=5)
                self.fail('非法输入应返回 400')
            except HTTPError as exc:
                self.assertEqual(exc.code, 400)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_cli_writes_report_and_supports_objective(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'report.json'
            proc = subprocess.run(
                [sys.executable, '-m', 'linkweir', 'nightshift',
                 str(EXAMPLE), '--objective', 'fewest_reconnects', '--out', str(out)],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('spread-more-minutes-low-rate', proc.stdout)
            self.assertIn('★ 用户当前目标', proc.stdout)
            report = json.loads(out.read_text(encoding='utf-8'))
            self.assertTrue(report['feasible'])
            self.assertEqual(report['recommendation']['fewest_reconnects']['plan_id'],
                             'spread-more-minutes-low-rate')


if __name__ == '__main__':
    unittest.main()
