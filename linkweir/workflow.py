"""Workflow walkthroughs for quota-constrained approval.

The checks share the served examples: ``quota.json`` (two duty groups with
different thresholds), ``luxia.json`` (both plans derived from the sample
manoeuvre), and the sample topology.  No group check replays the network a
second time for a second group; they all reuse one sealed replay.
"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .application import Workbench
from .vault.folder import FolderVault
from .web.server import create_server

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def load(name):
    return json.loads((EXAMPLES / name).read_bytes())


def observe(name, call, vault):
    sample = call('example')
    original = sample['snapshot']
    ident = call('topologies', original)['id']
    body = {'snapshot_id': ident, 'plan': sample['plan']}
    quota = load('quota.json')
    luxia = load('luxia.json')
    if name == 'import':
        permuted = json.loads(json.dumps(original))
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
        newer = json.loads(json.dumps(original))
        span = next(row for row in newer['spans'] if row['id'] == 'fn-a')
        span['source'] = 'marsh'
        newer_id = call('topologies', newer, 201)['id']
        diff = call(f'revisions/{ident}/{newer_id}')
        require(diff['spans']['changed'] == [{'id': 'fn-a', 'state': 'replaced', 'fields': ['source']}], '同名线路换端点必须标记为替换')
        call(f'revisions/{ident}/' + '0' * 64, expect=404)
    elif name == 'derive':
        derived = call('derive', body)
        require(derived['basis']['order'] == 'wo-coast' and derived['basis']['blocked'] == 27, '派生选择须由单独重放的阻断分钟决定')
        require(call('draft', {'snapshot_id': ident, 'plan': derived['plans']['handover']})['plan'] == luxia['plans']['handover'], '交接计划必须与存档示例一致')
        require(call('draft', {'snapshot_id': ident, 'plan': derived['plans']['blink']})['plan'] == luxia['plans']['blink'], '一分钟恢复计划必须与存档示例一致')
        broken = json.loads(json.dumps(body))
        broken['plan']['orders'] = []
        call('derive', broken, 400)
    elif name in ('quota', 'approve', 'groups', 'reviews') and name == 'quota':
        result = call('quota', {'snapshot_id': ident, 'policy': quota})
        require(result['policy'][0]['id'] == 'coast-watch' and len(result['policy']) == 2, '两个用户组都须保留')
        require([member['demand'] for member in result['policy'][1]['members']] == ['gold-pulse', 'shore-sync', 'silver-relay'], '组成员须按需求 ID 规范排序')
        require(result['policy'][0]['total'] == 26, '全组总量须保留整数分钟')
        broken = json.loads(json.dumps(quota))
        broken['groups'][0]['members'].append({'demand': 'ns-missing', 'continuous': 5})
        call('quota', {'snapshot_id': ident, 'policy': broken}, 400)
        broken = json.loads(json.dumps(quota))
        broken['groups'][0]['members'].append({'demand': 'shore-sync', 'continuous': 5})
        call('quota', {'snapshot_id': ident, 'policy': broken}, 400)
    elif name == 'approve':
        handover = call('assess', {'snapshot_id': ident, 'plan': luxia['plans']['handover'],
                                   'policy': quota, 'reviews': luxia['reviews']})
        require(not handover['verdict']['approved'], '同分钟交接计划必须同时违反两个组')
        kinds = {(row['group'], row['kind']) for row in handover['verdict']['violations']}
        require(('relay-watch', 'continuous') in kinds and ('coast-watch', 'total') in kinds, '连续中断与全组总量须分别判定')
        blink = call('assess', {'snapshot_id': ident, 'plan': luxia['plans']['blink'],
                                'policy': quota, 'reviews': luxia['reviews']})
        require(blink['verdict']['approved'], '只恢复一分钟的计划应通过两个组')
        require(blink['verdict']['reviewed_minutes'] == 120, '复查并集须覆盖整段观察期一次')
    elif name == 'groups':
        sealed = call('assessments', {'snapshot_id': ident, 'plan': luxia['plans']['handover'], 'policy': quota}, 201)
        require(sealed['verdict']['approved'] is False, '默认复查窗口应覆盖整个观察期')
        replay = call(f"archive/{sealed['replay_id']}")
        require(replay['result_hash'] == sealed['replay_hash'], '两个组必须共享同一次重放结果')
        for group in ('relay-watch', 'coast-watch'):
            checked = call(f"assessments/{sealed['id']}/groups/{group}")
            require(checked['verified'] and not checked['approved'], '每组都能独立复核同一份档案')
        whole = call(f"assessments/{sealed['id']}/verify")
        require(whole['verified'] and not whole['approved'] and len(whole['groups']) == 2, '整体复核须覆盖两个组')
        call(f"assessments/{sealed['id']}/groups/missing", expect=400)
    elif name == 'reviews':
        sealed = call('assessments', {'snapshot_id': ident, 'plan': luxia['plans']['handover'], 'policy': quota,
                                      'reviews': [{'id': 'shift', 'window': {'start': 0, 'end': 60}}]}, 201)
        require(sealed['verdict']['approved'], '首个复查窗口只覆盖到 60 分钟')
        follow = call(f"assessments/{sealed['id']}/reviews",
                      {'reviews': [{'id': 'late-shift', 'window': {'start': 60, 'end': 120}}]}, 201)
        require(follow['replay_id'] == sealed['replay_id'], '追加复查必须复用同一次重放')
        require(follow['verdict']['reviewed'] == [[0, 120]], '重叠复查须合并为一份并集')
        require(follow['verdict']['added'] == [[60, 120]] and follow['verdict']['carried_minutes'] == 60, '只把新增分钟计入追加部分')
        require(not follow['verdict']['approved'], '追加复查后同分钟交接须被判为违反')
        again = call(f"assessments/{sealed['id']}/reviews",
                     {'reviews': [{'id': 'shift', 'window': {'start': 0, 'end': 120}}]}, 400)
        require(again.get('error'), '同一复查 ID 不能改成另一个窗口')
        call(f"assessments/{sealed['id']}/reviews", {'reviews': []}, 400)
        require(call(f"assessments/{sealed['id']}/verify")['approved'], '原始档案仍只覆盖前 60 分钟')
    elif name == 'boundaries':
        # Half-open edges, joining/leaving demands and group accumulation all
        # come from the replay tickets, never from the plan text.
        join = call('assess', {'snapshot_id': ident, 'policy': quota, 'reviews': [{'id': 'shift', 'window': {'start': 0, 'end': 120}}],
                               'plan': {'name': '加入与半开', 'window': {'start': 0, 'end': 120},
                                        'bindings': [], 'orders': [{'id': 'wo-coast', 'span': 'ei', 'start': 40, 'end': 90, 'cap': 0}]}})
        runs = {member['demand']: member['blocked'] for group in join['verdict']['groups']
                for member in group['members'] if member['blocked']}
        require(runs['silver-relay'] == [[40, 90]], '在观察期内加入的业务只从其起始段开始阻断')
        require(runs['shore-sync'] == [[50, 90]], '较晚加入的业务不得提前计为阻断')
        leave = call('assess', {'snapshot_id': ident, 'policy': quota,
                                'reviews': [{'id': 'shift', 'window': {'start': 0, 'end': 120}}],
                                'plan': {'name': '退出', 'window': {'start': 0, 'end': 120}, 'bindings': [],
                                         'orders': [{'id': 'wo-coast', 'span': 'ei', 'start': 58, 'end': 120, 'cap': 0}]}})
        runs = {member['demand']: member['blocked'] for group in leave['verdict']['groups']
                for member in group['members'] if member['blocked']}
        require(runs['silver-relay'] == [[58, 95]] and runs['shore-sync'] == [[58, 112]],
                '业务退出后的分钟不得计入阻断')
        plan = {'name': '同分钟拼接', 'window': {'start': 0, 'end': 120}, 'bindings': [],
                'orders': [{'id': 'wo-coast-a', 'span': 'ei', 'start': 40, 'end': 90, 'cap': 0},
                           {'id': 'wo-coast-b', 'span': 'ei', 'start': 90, 'end': 120, 'cap': 0}]}
        seam = call('assess', {'snapshot_id': ident, 'policy': quota, 'plan': plan,
                               'reviews': [{'id': 'shift', 'window': {'start': 0, 'end': 120}}]})
        runs = {member['demand']: member['blocked'] for group in seam['verdict']['groups']
                for member in group['members'] if member['blocked']}
        require(runs['silver-relay'] == [[40, 95]], '相接的半开阻断段必须合并为一段')
        counted = {group['id']: group['counted'] for group in seam['verdict']['groups']}
        require(counted['relay-watch'] == counted['coast-watch'], '两组须从同一次重放累计同一批阻断分钟')
        require(seam['verdict']['reviewed_minutes'] == 120, '半开复查窗口须覆盖 0–120 而不多一分钟')
        split = call('assess', {'snapshot_id': ident, 'policy': quota, 'plan': plan,
                                'reviews': [{'id': 'early', 'window': {'start': 0, 'end': 90}},
                                            {'id': 'late', 'window': {'start': 90, 'end': 120}}]})
        require(split['verdict']['reviewed'] == [[0, 120]], '相接的复查窗口须合并')
        require({group['id']: group['counted'] for group in split['verdict']['groups']} == counted,
                '窗口划分方式不得改变累计结果')
    else:
        raise ValueError(f'未知工作流 {name}')


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline',
             'seal', 'evidence', 'verify', 'revision', 'derive', 'quota', 'approve', 'boundaries',
             'groups', 'reviews')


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
                            response = urlopen(req, timeout=10)
                        except HTTPError as exc:
                            response = exc
                        with response:
                            status = response.status
                            result = json.load(response)
                        require(status == expect if expect else status in (200, 201), f'{path}: {status} {result.get("error", "")}')
                        return result

                    with urlopen(base, timeout=10) as homepage:
                        require('检修窗口预演'.encode() in homepage.read(), '应提供 HTML 工作台')
                    observe(workflow, call, vault)
                finally:
                    server.shutdown()
                    thread.join()
        print(f'OK {workflow}')
