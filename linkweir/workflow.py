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
        require(len(call('draft', body)['plan']['orders']) == 4, '已验证草案应保留全部作业')
        body['plan']['orders'][0]['end'] = 121
        call('draft', body, 400)
    elif name in ('sweep', 'route', 'compare', 'impact', 'timeline', 'split'):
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
            require(len(rows) == 14 and outcome['summary']['minutes']['blocked'] == 42, '时间切片与阻断分钟须对应')
            require(rows[0]['start'] == 0 and rows[-1]['end'] == 120 and all(a['end'] == b['start'] for a, b in zip(rows, rows[1:])), '时间段必须连续')
            body['plan']['window']['end'] = 0
            call('rehearse', body, 400)
        elif name == 'split':
            observe_split(call, body, rows, original)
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


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline', 'split', 'seal', 'evidence', 'verify', 'revision')


def observe_split(call, body, rows, original):
    twin = next(row for row in rows if row['start'] == 15)['rehearsal']
    ticket = next(item for item in twin['tickets'] if item['id'] == 'mirror-twin')
    require(ticket['status'] == 'blocked' and ticket['reason'] == 'split_capacity', '单路带不动时双路径申请必须整体阻断')
    paths = [item['path'] for item in ticket['split']['paths']]
    require(paths == [['ne', 'ei'], ['ns', 'se', 'ei']], '两条候选都应经过 ei 且 li 被时延预算排除')
    require(all(not item['feasible'] for item in ticket['split']['pairs']), 'ei 路径对无法满足每片下限')
    require(all('li' not in item['path'] for item in ticket['split']['paths']), '候选区间不应出现 li')
    require(twin['links']['ei']['used'] == 135, '任一片无法签出时两片都不得占用')

    ridge = next(row for row in rows if row['start'] == 95)['rehearsal']
    routed = next(item for item in ridge['tickets'] if item['id'] == 'mirror-ridge')
    require(routed['status'] == 'routed' and routed['kind'] == 'split', '可分流区间应签发双路径票')
    require(routed['slices'] == [65, 55] and sum(routed['slices']) == 120, '保留 li 余量策略应把更多流量放到 ei 路径')
    require(routed['paths'] == [['se', 'ei'], ['sl', 'li']], '应形成一条走 ei、一条走 li 的两片承载')
    require(ridge['links']['ei']['used'] == 140, '两片合计占用应在线路余量表中可核对')

    fixed = copy.deepcopy(body)
    fixed['plan']['bindings'].append({'demand': 'shore-sync', 'path': ['me', 'ei']})
    fixed_rows = call('rehearse', fixed)['result']['slices']
    fixed_slice = next(row for row in fixed_rows if row['start'] == 95)['rehearsal']
    shore = next(item for item in fixed_slice['tickets'] if item['id'] == 'shore-sync')
    require(shore['status'] == 'blocked' and shore['reason'] == 'fixed_capacity' and shore['limiters'] == ['ei'],
            '后入场固定路径必须看到两片合计扣减后的余量')
    require(fixed_slice['links']['ei']['used'] == 140, '阻断票不得回退已签发的两片占用')

    balanced_snapshot = copy.deepcopy(original)
    demand = next(item for item in balanced_snapshot['demands'] if item['id'] == 'mirror-ridge')
    demand['split']['policy'] = {'policy': 'balance'}
    balanced_id = call('topologies', balanced_snapshot)['id']
    balanced_rows = call('rehearse', {'snapshot_id': balanced_id, 'plan': body['plan']})['result']['slices']
    balanced_ticket = next(item for item in next(row for row in balanced_rows if row['start'] == 95)['rehearsal']['tickets']
                           if item['id'] == 'mirror-ridge')
    require(balanced_ticket['slices'] == [60, 60], '均衡策略应在可行分法中选择两片最接近的整数分法')

    bound = copy.deepcopy(body)
    bound['plan']['bindings'].append({'demand': 'mirror-ridge', 'path': [['se', 'ei'], ['sl', 'li']]})
    bound_rows = call('rehearse', bound)['result']['slices']
    bound_ticket = next(item for item in next(row for row in bound_rows if row['start'] == 95)['rehearsal']['tickets']
                        if item['id'] == 'mirror-ridge')
    require(bound_ticket['fixed'] and bound_ticket['slices'] == [65, 55], '固定双路径同样按策略选择整数分法')
    bad = copy.deepcopy(bound)
    bad['plan']['bindings'][-1]['path'] = [['se', 'ei']]
    call('rehearse', bad, 400)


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
