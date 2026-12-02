"""Bounded production HTTP walkthroughs for the sample network."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .application import Workbench
from .merge import build, load
from .vault.folder import FolderVault
from .web.server import create_server

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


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
    elif name == 'merge':
        junction_path = EXAMPLES / 'merge' / 'junction.json'
        document = load(junction_path)
        merged = document['snapshot']
        merged_id = call('topologies', merged)['id']
        require(call('topologies', merged)['id'] == merged_id, '重复导入合并拓扑必须得到同一标识')
        sites = {site['id']: site for site in merged['sites']}
        require({'jct-bp', 'jct-dd'} <= sites.keys(), '异名同站须按交界表合一')
        require('north_bp' not in sites and 'east_bpj' not in sites, '合一站点不应再保留班别名')
        require(sites['north_hub']['name'] == sites['east_hub']['name'] == '中继楼', '同名异站须各自保留')
        spans = {span['id']: span for span in merged['spans']}
        require((spans['north_fh-01']['source'], spans['north_fh-01']['target']) == ('jct-bp', 'jct-dd'), '北班 fh-01 方向须保留')
        require((spans['east_fh-01']['source'], spans['east_fh-01']['target']) == ('jct-dd', 'jct-bp'), '东班 fh-01 方向须保留')
        origin = {row['id']: row['from'] for row in document['manifest']['spans']}
        require(origin['north_fh-01'] == {'region': 'north', 'local': 'fh-01'}, '拼接清单须记录线号来源')
        require(origin['east_fh-01'] == {'region': 'east', 'local': 'fh-01'}, '同名平行线不得并为一条')
        body = {'snapshot_id': merged_id, 'plan': document['plan']}
        outcome = call('rehearse', body)['result']
        cut = next(row for row in outcome['slices'] if row['start'] == 30)
        ticket = next(row for row in cut['rehearsal']['tickets'] if row['id'] == 'cross-sync')
        require(ticket['reason'] == 'fixed_capacity' and ticket['limiters'] == ['north_fh-01'], '原作业须命中北班同名线而非东班')
        cut = next(row for row in outcome['slices'] if row['start'] == 58)
        ticket = next(row for row in cut['rehearsal']['tickets'] if row['id'] == 'east_eb-return')
        require(ticket['status'] == 'blocked' and ticket['reason'] == 'unreachable', '联合作业须关断东班返汇方向')
        sealed = call('archive', body, 201)
        archive = call(f"archive/{sealed['id']}")
        first = archive['result']['slices'][0]['rehearsal']['tickets'][0]
        require(first['id'] == 'cross-sync' and first['path'] == ['north_fn-a', 'north_fh-01', 'east_di'], '档案须保留跨区路径')
        require({origin[hop]['region'] for hop in first['path']} == {'north', 'east'}, '跨区路径须能回溯到两班记录')
        require(call(f"archive/{sealed['id']}/verify")['verified'], '合并档案须独立复算通过')
        changed = copy.deepcopy(json.loads(junction_path.read_text(encoding='utf-8')))
        changed['junctions'].append({'id': 'jct-hub', 'name': '中继楼', 'x': 41, 'y': 77, 'members': [{'region': 'north', 'site': 'hub'}, {'region': 'east', 'site': 'hub'}]})
        ledgers = {region: json.loads((junction_path.parent / spec['ledger']).read_text(encoding='utf-8'))
                   for region, spec in changed['regions'].items()}
        newer_id = call('topologies', build(changed, ledgers)['snapshot'])['id']
        diff = call(f'revisions/{merged_id}/{newer_id}')
        require('jct-hub' in diff['sites']['added'] and {'north_hub', 'east_hub'} <= set(diff['sites']['removed']), '交界合一须体现为站点更替')
        replaced = {row['id'] for row in diff['spans']['changed'] if row['state'] == 'replaced'}
        require({'north_nh-1', 'east_dh'} <= replaced, '交界变更受影响的线路须标记为替换')
    else:
        raise ValueError(f'未知工作流 {name}')


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline', 'seal', 'evidence', 'verify', 'revision', 'merge')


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
