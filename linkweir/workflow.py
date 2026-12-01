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
    elif name == 'council':
        base = call('archive', body, 201)
        left_plan = copy.deepcopy(sample['plan'])
        spire = next(order for order in left_plan['orders'] if order['id'] == 'wo-spire')
        spire['end'], spire['cap'] = 90, 20
        left_plan['orders'] = [order for order in left_plan['orders'] if order['id'] != 'wo-coast']
        left = call('archive', {'snapshot_id': ident, 'plan': left_plan}, 201)
        right_plan = copy.deepcopy(sample['plan'])
        right_plan['orders'].append({'id': 'wo-spire-b', 'name': '石脊备用端口', 'span': 'se',
                                     'start': 78, 'end': 96, 'cap': 50})
        next(order for order in right_plan['orders'] if order['id'] == 'wo-coast')['cap'] = 80
        right_plan['bindings'] = [{'demand': 'bulk-mirror', 'path': ['fm', 'me']}]
        right = call('archive', {'snapshot_id': ident, 'plan': right_plan}, 201)
        ids = {'base': base['id'], 'left': left['id'], 'right': right['id']}
        council = call('council', ids)
        items = {item['key']: item for item in council['items']}
        require(items['order:wo-spire']['state'] == 'auto' and items['order:wo-spire']['source'] == 'left',
                '甲班同时改作业结束和限额应整体自动采纳')
        require(items['order:wo-spire-b']['state'] == 'auto' and items['order:wo-spire-b']['source'] == 'right',
                '乙班给同条边新增相邻作业应自动采纳')
        require(items['order:wo-coast']['state'] == 'conflict' and items['order:wo-coast']['detail'] == 'delete-edit',
                '一侧删除而另一侧编辑同一作业必须构成冲突')
        require(items['binding:bulk-mirror']['state'] == 'auto', '单侧新增固定路径应自动采纳')
        overlap = [row for row in council['review'] if row['span'] == 'se']
        require(len(overlap) == 1 and overlap[0]['start'] == 78 and overlap[0]['end'] == 90,
                '相邻作业合并后变成实际重叠必须在确认前可见')
        require(overlap[0]['active']['merged'] == ['wo-spire', 'wo-spire-b']
                and overlap[0]['caps'] == {'merged': 20, 'left': 20, 'right': 50},
                '重叠段须对照两班各自限额')
        call('council/seal', {**ids, 'choices': {}}, 400)
        call('council/seal', {**ids, 'choices': {'order:wo-coast': 'nowhere'}}, 400)
        call('council/seal', {**ids, 'choices': {'order:wo-coast': 'right', 'order:ghost': 'left'}}, 400)
        foreign = call('archive', {'snapshot_id': call('topologies', {**original, 'name': '另一张网'}, 201)['id'],
                                   'plan': sample['plan']}, 201)
        call('council', {'base': base['id'], 'left': left['id'], 'right': foreign['id']}, 400)
        sealed = call('council/seal', {**ids, 'choices': {'order:wo-coast': 'right'}}, 201)
        require(call('council/seal', {**ids, 'choices': {'order:wo-coast': 'right'}}, 201) == sealed,
                '相同合议结果重复封存必须同标识')
        archive = call(f"archive/{sealed['id']}")
        provenance = {item['key']: item for item in archive['merge']['items']}
        require(provenance['order:wo-spire']['fields'] == {'name': 'base', 'span': 'base', 'cap': 'left',
                                                           'start': 'base', 'end': 'left'},
                '合并结果重放须说明字段来自哪一班')
        require(provenance['order:wo-coast']['choice'] == 'right', '值班员逐项处置须入档')
        require(provenance['order:wo-spire-b']['fields']['cap'] == 'right', '新增作业字段须记为乙班来源')
        require(any(row['span'] == 'se' for row in archive['merge']['review']),
                '已成功合并仍须复核的叠加项须随档案保存')
        require(call(f"archive/{sealed['id']}/verify")['verified'], '合并档案须独立复算通过')
        require(call('archive')['ids'] == sorted([base['id'], left['id'], right['id'], foreign['id'], sealed['id']]),
                '合议只应新增一份合并档案')
    else:
        raise ValueError(f'未知工作流 {name}')


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline', 'seal', 'evidence', 'verify', 'revision', 'council')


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
