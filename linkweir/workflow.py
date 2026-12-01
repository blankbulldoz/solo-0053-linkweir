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
    elif name == 'drill':
        inventory = call('drill/groups', {'snapshot_id': ident})
        group_ids = [group['id'] for group in inventory['groups']]
        require({'ridge', 'shared-port'} <= set(group_ids), '风险组清单应包含 ridge 与 shared-port')
        ridge = next(group for group in inventory['groups'] if group['id'] == 'ridge')
        require(ridge['spans'] == ['ne', 'ns', 'sl'], 'ridge 成员应为 ne、ns、sl')
        payload = {'snapshot_id': ident, 'plan': sample['plan'],
                   'modes': ['solo', 'extra', 'plan'],
                   'groups': ['ridge', 'shared-port'], 'extra': {'span': 'ei'}}
        batch = call('drill/batch', payload)
        require(batch['status'] == 'completed' and len(batch['items']) == 6, '矩阵应产出 6 份组结果')
        by_key = {(item['mode'], item['group']): item for item in batch['items']}
        require(all(item['status'] == 'completed' and item['id'] for item in batch['items']),
                '每个组都应有内容寻址证据 ID')
        call('drill/batch', {**payload, 'groups': ['no-such-group']}, 400)
        call('drill/batch', {**payload, 'modes': ['extra'], 'extra': None}, 400)
        call('drill/groups', {'snapshot_id': '0' * 64}, expect=404)
        single = call('drill/group', {'snapshot_id': ident, 'mode': 'solo', 'group': 'ridge'})
        require(single['kind'] == 'linkweir-risk-group-drill-artifact/v1', '单组入口应返回组证据')
        for item in batch['items']:
            run = call(f"drill/runs/{item['id']}")
            require(run['id'] == item['id'] and run['result']['kind'] == 'linkweir-risk-group-drill-result/v1',
                    '组证据读回应包含完整结果')
            verdict = call(f"drill/runs/{item['id']}/verify")
            require(verdict['verified'] is True, '组证据应能独立复算')
            downloaded = call(f"drill/runs/{item['id']}/download")
            require(downloaded['id'] == item['id'], '下载内容应与读回一致')

        def run_artifact(mode, group):
            return call(f"drill/runs/{by_key[(mode, group)]['id']}")['result']

        ridge_solo = run_artifact('solo', 'ridge')
        require(ridge_solo['summary']['dropped_demand_ids'] == ['silver-relay'],
                'ridge 单组退出应首先掉线 silver-relay')
        first = ridge_solo['impact']['first_drops'][0]['first_drop']
        require(first['at_minute'] == 15 and first['reason'] == 'unreachable',
                'silver-relay 应在第 15 分钟无可达线路')
        sp_solo = run_artifact('solo', 'shared-port')
        require(sp_solo['summary']['dropped_demand_ids'] == ['east-return'],
                'shared-port 单组退出应首先掉线 east-return')
        ridge_extra = run_artifact('extra', 'ridge')
        require(ridge_extra['summary']['dropped_demand_ids'] == ['silver-relay', 'gold-pulse'],
                'ridge 叠加半程 ei 后掉线顺序应为 silver、gold')
        gold = next(row for row in ridge_extra['impact']['first_drops']
                    if row['demand_id'] == 'gold-pulse')
        require(gold['first_drop']['at_minute'] == 60 and gold['first_drop']['reason'] == 'unreachable',
                'gold-pulse 应在半程第 60 分钟新增掉线')
        sp_plan = run_artifact('plan', 'shared-port')
        require(sp_plan['summary']['dropped_demand_ids'] == ['east-return', 'silver-relay'],
                '原定检修叠加 shared-port 应出现 east-return 与 silver-relay 连锁掉线')
        silver = next(row for row in sp_plan['impact']['first_drops']
                      if row['demand_id'] == 'silver-relay')
        require(silver['first_drop']['at_minute'] == 65
                and silver['first_drop']['limiters'] == ['sl', 'li'],
                'silver-relay 应在 65 分段被 sl、li 容量阻断')
    else:
        raise ValueError(f'未知工作流 {name}')


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline', 'seal', 'evidence', 'verify', 'revision', 'drill')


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
