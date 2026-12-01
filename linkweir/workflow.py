"""Bounded production HTTP walkthroughs for the sample network."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .application import Workbench
from .vault.folder import FolderVault
from .web.server import create_server

GROWTH_EXAMPLE = Path(__file__).resolve().parents[1] / 'examples' / 'growth-strait.json'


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
    elif name in ('growth', 'probe'):
        scenario = json.loads(GROWTH_EXAMPLE.read_bytes())
        anchor = call('topologies', scenario['snapshot'])
        payload = {'snapshot_id': anchor['id'], 'plan': scenario['plan']}
        verified = call('draft', payload)['plan']
        require(len(verified['profiles']) == 2, '同一份维护计划须保存两条增长曲线')
        outcome = call('rehearse', payload)['result']
        require(set(outcome) == {'ruleset', 'curves'} and len(outcome['curves']) == 2, '增长试算须逐曲线返回结果')
        inflight, newcomer = outcome['curves']
        require(inflight['id'] == 'curve-inflight' and newcomer['id'] == 'curve-newcomer', '曲线身份须保留')
        first = inflight['first_exhaustion']
        require(first and first['minute'] == 45, '须从首个容量耗尽分钟开始报告')
        require(any(span['span'] == 'bd' and span['carried'] == ['d1-gold'] for span in first['spans']),
                '首个耗尽须能跳回具体承载需求')
        overlap = next(row for row in inflight['slices'] if row['start'] == 50)
        gold = next(ticket for ticket in overlap['rehearsal']['tickets'] if ticket['id'] == 'd1-gold')
        require(gold['status'] == 'blocked' and gold['origin']['rule'] == 'lad-gold-a'
                and gold['origin']['request'] == 'REQ-GOLD-2041', '阻断须按实际涨速重排并保留规则与原始请求证据')
        late = next(row for row in inflight['slices'] if row['start'] == 105)
        require(all(ticket['id'] != 'd1-gold' for ticket in late['rehearsal']['tickets']),
                '跨业务结束时刻的阶梯不得虚增已下线业务')
        joined = next(row for row in newcomer['slices'] if row['start'] == 30)
        require(any(ticket['id'] == 'add-d4' for ticket in joined['rehearsal']['tickets']),
                '新业务只能在自身起点之后加入')
        before_join = next(row for row in newcomer['slices'] if row['start'] == 20)
        require(all(ticket['id'] != 'add-d4' for ticket in before_join['rehearsal']['tickets']),
                '加入时刻之前不得出现新业务')
        bad = copy.deepcopy(payload)
        bad['plan']['profiles'][0]['ladders'][0]['tier'] = 'platinum'
        call('rehearse', bad, 400)
        bad = copy.deepcopy(payload)
        bad['plan']['profiles'].append(copy.deepcopy(bad['plan']['profiles'][0]))
        call('rehearse', bad, 400)
        sealed = call('archive', payload, 201)
        if name == 'probe':
            evidence = call('probe', {'snapshot_id': anchor['id'], 'plan': scenario['plan'],
                                      'profile': 'curve-inflight', 'minute': 55})
            ticket = next(item for item in evidence['rehearsal']['tickets'] if item['id'] == 'd1-gold')
            require(ticket['origin'] == gold['origin'], '单点取证须与全量重放同源')
            require(evidence['minute'] == 55 and evidence['profile']['id'] == 'curve-inflight', '取证须锚定分钟与曲线')
            archived = call('probe', {'archive_id': sealed['id'], 'profile': 'curve-newcomer', 'minute': 65})
            add = next(item for item in archived['rehearsal']['tickets'] if item['id'] == 'add-d4')
            require(add['origin']['kind'] == 'addition_step' and add['origin']['at'] == 60
                    and add['origin']['request'] == 'REQ-SILVER-3188', '档案取证须解释涨速来自哪条规则和原始请求')
            call('probe', {'snapshot_id': anchor['id'], 'plan': scenario['plan'],
                           'profile': 'curve-newcomer', 'minute': 120}, 400)
            call('probe', {'snapshot_id': anchor['id'], 'plan': scenario['plan'],
                           'profile': 'missing', 'minute': 10}, 400)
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


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline', 'seal', 'evidence', 'verify', 'revision', 'growth', 'probe')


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
