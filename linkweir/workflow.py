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
    elif name == 'nightshift':
        ns_doc = call('nightshift/example')
        transfer = ns_doc['transfer']
        require(transfer['volume_mb'] == 30000 and transfer['earliest_start'] == 28
                and transfer['latest_finish'] == 240, '夜班输入总量与时间窗不符')
        require(transfer['rate_tiers'] == [20, 40, 60]
                and transfer['max_pause_minutes'] == 10
                and transfer['delay_limit_ms'] == 18, '夜班速率档/暂停/时延输入不符')
        report = call('nightshift/plan', ns_doc)
        require(report['feasible'], '夜谷场景应存在可行编排')
        burst = report['plans']['burst']
        spread = report['plans']['spread']
        require(burst['validation']['ok'] and spread['validation']['ok'], '两类交付排法都必须通过复核')
        require(burst['id'] == 'burst-few-windows-full-rate' and spread['id'] == 'spread-more-minutes-low-rate',
                '两类排法应有稳定语义 ID')
        require(burst['metrics']['completion_min'] == 158 and burst['metrics']['run_count'] == 4,
                f"满档排法应为 158 分钟/4 段，实际 {burst['metrics']['completion_min']}/{burst['metrics']['run_count']}")
        require(spread['metrics']['completion_min'] == 228 and spread['metrics']['run_count'] == 1,
                f"低速排法应为 228 分钟/1 段，实际 {spread['metrics']['completion_min']}/{spread['metrics']['run_count']}")
        require(burst['metrics']['completion_min'] < spread['metrics']['completion_min'],
                '满档排法应更早完成')
        require(spread['metrics']['run_count'] < burst['metrics']['run_count'],
                '低速铺开排法应更少连接段')
        require(report['recommendation']['earliest_finish']['plan_id'] == burst['id'], '较早完成推荐应指向满档排法')
        require(report['recommendation']['fewest_reconnects']['plan_id'] == spread['id'], '较少重开推荐应指向低速排法')
        codes = {violation['code'] for plan in report['rejected_candidates']
                 for violation in plan['validation']['violations']}
        require({'pause_exceeded', 'route_latency'} <= codes, f'直觉反例应覆盖暂停与时延失败，实际 {codes}')
        gap_failure = next(v for plan in report['rejected_candidates']
                           for v in plan['validation']['violations'] if v['code'] == 'pause_exceeded')
        require(gap_failure['pause_minutes'] == 89 and gap_failure['limit_minutes'] == 10,
                '两个短空档之间的暂停应为 89 分钟并超过 10 分钟上限')
        delay_route = next(route for route in report['routes'] if not route['delay_ok'])
        require(delay_route['delay_ms'] == 27 and delay_route['path'] == ['d-ws', 'd-sk', 'd-kl'],
                '应自动核查出 27ms 的高容量绕行路线')
        require(report['online_view']['summary']['minutes'].get('blocked') == 60,
                '维护期间原在线 gold 需求应有 60 个阻断分钟，状态需与夜班同报告查看')
        for plan_id, rows in report['accounting']['link_slices'].items():
            require(all(row['combined_peak_mbps'] <= row['cap_mbps']
                         and row['headroom_after_night_mbps'] >= 0 for row in rows),
                    f'{plan_id} 逐切片合计占用不得超过线路限额')
        # 直接调用纯函数，确认 HTTP 之外的 Python 入口与报告可复算。
        from .nightshift import plan_night_shift
        require(plan_night_shift(ns_doc)['ruleset'] == report['ruleset'], 'Python 入口应返回同一规约报告')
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
    else:
        raise ValueError(f'未知工作流 {name}')


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline',
             'seal', 'evidence', 'verify', 'revision', 'nightshift')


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
