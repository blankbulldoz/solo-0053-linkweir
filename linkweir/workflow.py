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
    elif name in ('campaign', 'quota', 'blocking', 'shortfall', 'handover'):
        campaign = sample['campaign']
        body = {'snapshot_id': ident, 'campaign': campaign}
        outcome = call('schedule', body)
        require(outcome['planned'], '示例排程必须存在全期排法')
        evidence = outcome['evidence']
        starts = evidence['starts']
        if name == 'campaign':
            require(set(starts) == {job['id'] for job in campaign['jobs']}, '每个作业都必须获得起点')
            require(evidence['violations'] == [], '排定的计划不得违反任何约束')
            require(evidence['naive']['status'] == 'blocked', '首周期最早位置会把后一个作业挤掉')
            require(evidence['naive']['starts'] != starts, '精确排法必须区别于贪心排法')
            require(len(evidence['consumption']['cycles']) == 3, '三个周期逐周期给出证据')
        elif name == 'quota':
            require([row['id'] for row in evidence['consumption']['cycles']]
                    == ['day-one', 'day-two', 'day-three'], '周期必须首尾相接')
            for row in evidence['consumption']['cycles']:
                for tier, used in row['used'].items():
                    require(used <= row['quotas'][tier], '实际消耗不得超过额度')
            for job in evidence['consumption']['jobs']:
                require(sum(piece['minutes'] for piece in job['cycles']) == job['duration'],
                        '作业各周期分钟之和必须等于其时长')
            long_job = next(row for row in evidence['consumption']['jobs'] if row['job'] == 'wo-splice')
            require(long_job['minutes'] == 250 and len(long_job['cycles']) == 2, '跨界限的长作业必须分摊到两个周期')
            for row in evidence['consumption']['cycles']:
                require(sum(line['minutes'] for line in row['jobs']) == sum(row['used'].values()),
                        '每周期逐作业分钟必须与该周期实际消耗一致')
        elif name == 'blocking':
            require(all(row['ok'] for row in evidence['gaps']), '同组相邻作业必须留出空挡')
            require(evidence['gaps'][0]['separation'] >= evidence['gaps'][0]['required'], '空挡分钟必须达标')
            bad = copy.deepcopy(campaign)
            bad['gap'] = 500
            infeasible = call('schedule', {'snapshot_id': ident, 'campaign': bad})
            require(not infeasible['planned'] and infeasible['diagnosis']['first'], '空挡过长时须给出首个待查约束')
            require(infeasible['diagnosis']['first']['kind'] == 'gap',
                    '空挡过长时最先复查的应是风险空挡约束')
        elif name == 'shortfall':
            tight = copy.deepcopy(campaign)
            tight['cycles'][1]['quotas']['bulk'] = 90
            infeasible = call('schedule', {'snapshot_id': ident, 'campaign': tight})
            require(not infeasible['planned'], '额度过紧时不得造假通过')
            diagnosis = infeasible['diagnosis']
            require(diagnosis['status'] == 'infeasible' and diagnosis['first'], '应指出最先需要复查的约束组合')
            require(diagnosis['first']['kind'] == 'quota' and diagnosis['first']['cycle'] == 'day-one',
                    '最先复查的应是首个周期的额度')
        elif name == 'handover':
            jia = call('audit', {'snapshot_id': ident, 'campaign': campaign,
                                 'starts': starts, 'team': 'jia'})
            yi = call('audit', {'snapshot_id': ident, 'campaign': campaign,
                                'starts': starts, 'team': 'yi'})
            require(jia['ok'] and [row['id'] for row in jia['cycles']] == ['day-one', 'day-three'],
                    '甲班只能核对属于自身的周期')
            require(yi['ok'] and [row['id'] for row in yi['cycles']] == ['day-two'],
                    '乙班只能核对属于自身的周期')
            require(jia['totals'] != yi['totals'], '两个班组各自核对不同的周期额度')
            locked = {ident: starts[ident] for ident in starts if ident != 'wo-feeder'}
            moved = call('adjust', {'snapshot_id': ident, 'campaign': campaign, 'locked': locked,
                                    'open_jobs': ['wo-feeder']})
            require(moved['planned'] and moved['moved'] == ['wo-feeder'], '锁定后只调整可动作业')
            require(moved['evidence']['violations'] == [], '调整后全期仍须可行')
            require(all(moved['evidence']['starts'][ident] == starts[ident]
                        for ident in locked), '锁定起点不得移动')
            later = call('adjust', {'snapshot_id': ident, 'campaign': campaign,
                                    'locked': {'wo-splice': starts['wo-splice'],
                                               'wo-brace': starts['wo-brace']},
                                    'open_jobs': ['wo-feeder', 'wo-branch']})
            require(later['planned'] and later['evidence']['violations'] == [],
                    '两个班组可分别核对后继续调整剩余作业')
            require(later['evidence']['starts']['wo-splice'] == starts['wo-splice']
                    and later['evidence']['starts']['wo-brace'] == starts['wo-brace'],
                    '调整不得破坏已承诺的长作业')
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
             'seal', 'evidence', 'verify', 'revision', 'campaign', 'quota', 'blocking', 'shortfall',
             'handover')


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
