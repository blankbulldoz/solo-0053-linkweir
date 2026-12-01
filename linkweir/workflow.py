"""Bounded production HTTP walkthroughs for the sample network."""
import copy
import json
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .application import Workbench
from .vault.folder import FolderVault
from .web.server import create_server


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def observe(name, call, vault):
    sample = call('example')
    original = sample['snapshot']
    ident = call('topologies', original)['id']
    body = {'snapshot_id': ident, 'plan': sample['plan']}
    if name == 'import':
        permuted = copy.deepcopy(original)
        permuted['spans'].reverse()
        require(call('topologies', permuted)['id'] == ident, '线路排列不应改变标识')
        permuted['spans'].append(permuted['spans'][0])
        call('topologies', permuted, 400)
        require(call('topologies')['ids'] == [ident], '失败的导入不应留下拓扑')
    elif name == 'inventory':
        require(call('topologies')['ids'] == [ident], '导入拓扑应可枚举')
        topology = call(f'topologies/{ident}')['snapshot']
        require(len(topology['spans']) == 14 and len(topology['sites']) == 8, '拓扑需要包含站点和线路')
        call('topologies/' + '0' * 64, expect=404)
    elif name == 'maintenance':
        require(len(call('draft', body)['plan']['orders']) == 3, '已验证草案应保留全部作业')
        body['plan']['orders'][0]['end'] = 121
        call('draft', body, 400)
    elif name in ('sweep', 'route', 'compare', 'impact', 'timeline'):
        if name == 'route':
            body['plan']['bindings'] = [{'demand': 'gold-pulse', 'path': ['fn-a', 'ns', 'se', 'ei']}]
        outcome = call('rehearse', body)['result']
        rows = outcome['slices']
        overlap = next(row for row in rows if row['start'] == 58)
        if name == 'sweep':
            require(overlap['rehearsal']['links']['se'] == {'cap': 0, 'used': 0, 'orders': ['wo-spire']}, '维护关闭必须优先于承载')
            blocked = [ticket for ticket in overlap['rehearsal']['tickets'] if ticket['status'] == 'blocked']
            require(len(blocked) == 1 and blocked[0]['id'] == 'shore-sync', '共享余量应阻断沿岸同步')
        elif name == 'route':
            gold = overlap['rehearsal']['tickets'][0]
            require(gold['fixed'] and gold['reason'] == 'fixed_capacity' and gold['limiters'] == ['fn-a', 'se'], '固定路线必须给出实际限额边')
            body['plan']['bindings'][0]['path'] = ['en', 'ns', 'se', 'ei']
            call('rehearse', body, 400)
        elif name == 'compare':
            gold = next(change for change in overlap['changes'] if change['id'] == 'gold-pulse')
            require(gold['before'][0] == 'fn-a' and gold['after'][0] == 'fm', '维护前后应记录两条路线')
            body['plan']['orders'] = []
            require(call('rehearse', body)['result']['summary']['changes'] == {}, '无变更草案应产生空差异')
        elif name == 'impact':
            row = next(risk for risk in overlap['risks'] if risk['id'] == 'west-duct')
            require(row['spans'] == ['fn-a', 'fn-b'] and row['available'] == row['spans'], '共同风险并行边可同时处于可用状态')
            backbone = next(risk for risk in overlap['risks'] if risk['id'] == 'backbone')
            require(backbone['available'] == ['ie'] and backbone['crossing'] == ['gold-pulse'], '停用线路不能算成该组有效路线')
        elif name == 'timeline':
            require(len(rows) == 14 and outcome['summary']['minutes']['blocked'] == 27, '时间切片与阻断分钟须对应')
            require(rows[0]['start'] == 0 and rows[-1]['end'] == 120 and all(a['end'] == b['start'] for a, b in zip(rows, rows[1:])), '时间段必须连续')
            body['plan']['window']['end'] = 0
            call('rehearse', body, 400)
    elif name in ('seal', 'evidence', 'verify'):
        sealed = call('archive', body, 201)
        path = f"archive/{sealed['id']}"
        if name == 'seal':
            require(call('archive', body, 201) == sealed, '相同资料重复封存必须同标识')
            require(call('archive')['ids'] == [sealed['id']], '相同档案只存一份')
        elif name == 'evidence':
            archive = call(path)
            require(call(path + '/download') == archive and archive['result_hash'] == sealed['result_hash'], '下载与读回须完全一致')
            call('archive/' + '0' * 64, expect=404)
        elif name == 'verify':
            vault.file('topologies', ident).unlink()
            require(call(path + '/verify')['verified'], '档案须脱离当前拓扑独立复算')
            archive = call(path)
            archive['result']['slices'][0]['rehearsal']['links']['ei']['used'] += 1
            vault.file('records', sealed['id']).write_text(json.dumps(archive), encoding='utf-8')
            call(path + '/verify', expect=409)
    elif name == 'revision':
        newer = copy.deepcopy(original)
        span = next(row for row in newer['spans'] if row['id'] == 'fn-a')
        span['source'] = 'marsh'
        newer_id = call('topologies', newer, 201)['id']
        diff = call(f'revisions/{ident}/{newer_id}')
        require(diff['spans']['changed'] == [{'id': 'fn-a', 'state': 'replaced', 'fields': ['source']}], '同名线路换端点必须标记为替换')
        call(f'revisions/{ident}/' + '0' * 64, expect=404)
    elif name == 'probes':
        notes = call('probes/example')
        raw = json.dumps(notes, ensure_ascii=False)
        require('fn-a' in raw and 'fn-b' in raw and '"ns"' in raw, '探针笔记必须包含 fn-a、fn-b 与共享 ns')
        require(len(notes['observations']) >= 6 and len(notes['paths']) >= 4, '笔记应包含多条观测与候选路径')
        calibrated = call('probes/calibrate', {'notes': notes})['calibration']
        summary = calibrated['summary']
        require(summary['contradictory'] == 1, '必须恰好隔离一份互相矛盾的观测')
        bad = calibrated['contradictions'][0]
        require(bad['observation'] == 'note-bad-clock' and bad['kind'] == 'interval_inconsistent',
                '矛盾观测应被识别为区间无解')
        g1a = next(o for o in calibrated['observations'] if o['id'] == 'note-g1-a')
        require(g1a['status'] == 'ambiguous' and g1a['feasible_paths'] == ['PA', 'PB'],
                'fn-a/fn-b 并行观测必须保留两套可行解释')
        g1b = next(o for o in calibrated['observations'] if o['id'] == 'note-g1-b')
        require(set(g1b['feasible_paths']) == {'PA', 'PB'}, '第二组北径观测同样不可区分并行线')
        barred = [e for e in calibrated['maintenance_exclusions']
                  if e['observation'] == 'note-g2-d' and e['path'] == 'PC' and e['span'] == 'se']
        require(len(barred) == 1 and barred[0]['orders'] == ['wo-spire'],
                '维护停用路径不得用于解释观测并须记录作业')
        g2d = next(o for o in calibrated['observations'] if o['id'] == 'note-g2-d')
        require(g2d['feasible_paths'] == ['PE'], '维护排除后应只剩可用的 PE 解释')
        ranges = {row['span']: row for row in calibrated['ranges']}
        require(ranges['ns']['status'] == 'identified' and abs(ranges['ns']['range'][1] - 4.0) < 0.01,
                '共享 ns 应由两组观测与直测收窄')
        require(ranges['fn-a']['status'] == 'unresolved' and ranges['fn-a']['range'] == [2.0, 5.0],
                '并行 fn-a 在歧义解释下应保持保守宽区间')
        require(ranges['fn-b']['status'] == 'unresolved' and ranges['fn-b']['range'] == [3.0, 6.0],
                '并行 fn-b 在歧义解释下应保持保守宽区间')
        joint = calibrated['joint_scenarios']
        require(joint['enumerated'] and joint['total'] == 8 and joint['feasible'] == 8,
                '解释场景枚举应全部区间可行')
        require(set(joint['explanations']['note-g1-a']) == {'PA', 'PB'}, '联合枚举须确认两套解释并存')

        analysis = call('probes/calibrate', {'notes': notes, 'snapshot': original, 'plan': sample['plan']})
        carrying = analysis['carrying']
        require(carrying['nominal']['summary']['minutes'].get('blocked') == 27,
                '探针对照的标称画像必须复现 27 阻断需求分钟')
        require(carrying['conservative']['summary']['minutes'].get('blocked') == 117,
                '保守区间上界画像应给出更保守的承载结果（117 分钟）')
        east = next(c for c in analysis['cap_checks'] if c['demand'] == 'east-return')
        require(east['conclusion'] == 'indeterminate' and east['limit'] == 9,
                'en 区间跨 9 ms 上限时结论应为不能定论')
        top_option = analysis['refinement_options'][0]
        require(top_option['path'] == 'R-EN' and top_option['recovered_blocked_minutes'] == 70,
                '补测杠杆排序应把回程单跳 en 列为最高优先级并恢复 70 分钟')

        refined_en = call('probes/calibrate', {
            'notes': notes, 'snapshot': original, 'plan': sample['plan'],
            'refine': {'path': 'R-EN', 'measured': 6.0, 'error': 0.2, 'at': 90}})
        require(refined_en['carrying']['refined']['summary']['minutes'].get('blocked') == 47,
                '补测 en 后阻断应降为 47 需求分钟')
        east_ref = next(c for c in refined_en['refined_cap_checks'] if c['demand'] == 'east-return')
        require(east_ref['conclusion'] == 'supported', '补测收窄 en 后应能支持 9 ms 上限')

        refined_pa = call('probes/calibrate', {
            'notes': notes, 'snapshot': original, 'plan': sample['plan'],
            'refine': {'path': 'PA', 'measured': 7.0, 'error': 0.2, 'at': 90}})
        fn_a = next(r for r in refined_pa['calibration']['ranges'] if r['span'] == 'fn-a')
        require(abs(fn_a['range'][0] - 2.8) < 0.05 and abs(fn_a['range'][1] - 3.6) < 0.05,
                '带标签补测 PA 应收窄 fn-a 至约 [2.8, 3.6]')
        g1a_after = next(o for o in refined_pa['calibration']['observations'] if o['id'] == 'note-g1-a')
        require(g1a_after['feasible_paths'] == ['PA', 'PB'], '历史歧义观测的两套解释不应被补测改写')

        bad_notes = copy.deepcopy(notes)
        bad_notes['observations'][0]['paths'] = ['PATH-DOES-NOT-EXIST']
        call('probes/calibrate', {'notes': bad_notes}, 400)
        call('probes/calibrate', {'notes': notes, 'plan': sample['plan']}, 400)
        call('probes/calibrate', {'notes': notes, 'refine': {'path': 'NOPE', 'measured': 1, 'error': 0.1}}, 400)
    else:
        raise ValueError(f'未知工作流 {name}')


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline', 'seal', 'evidence', 'verify', 'revision', 'probes')


def check(name):
    for workflow in WORKFLOWS if name == 'all' else (name,):
        with TemporaryDirectory(prefix='linkweir-walkthrough-') as root:
            vault = FolderVault(root)
            with create_server('127.0.0.1', 0, Workbench(vault), quiet=True) as server:
                thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .02})
                thread.start()
                try:
                    base = f'http://127.0.0.1:{server.server_port}/'

                    def call(path, body=None, expect=None):
                        data = None if body is None else json.dumps(body).encode('utf-8')
                        req = Request(base + 'api/' + path, data, {'Content-Type': 'application/json'})
                        try:
                            response = urlopen(req, timeout=5)
                        except HTTPError as exc:
                            response = exc
                        with response:
                            status = response.status
                            result = json.load(response)
                        require(status == expect if expect else status in (200, 201), f'{path}: {status} {result.get("error", "")}')
                        return result

                    with urlopen(base, timeout=5) as homepage:
                        require('检修窗口预演'.encode() in homepage.read(), '应提供 HTML 工作台')
                    observe(workflow, call, vault)
                finally:
                    server.shutdown()
                    thread.join()
        print(f'OK {workflow}')
