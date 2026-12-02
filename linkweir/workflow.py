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


START_CHAIN = {
    'steps': [{'span': 'ei', 'cap': 102, 'minutes': 6},
              {'span': 'se', 'cap': 0, 'minutes': 10}],
    'gaps': [8],
}

WEEK = 10_080


def sample_week(sample):
    """Seven copies of the sample demands plus one gold demand that spans the week."""
    snapshot = copy.deepcopy(sample['snapshot'])
    demands = []
    for day in range(7):
        for demand in snapshot['demands']:
            copied = dict(demand)
            copied['id'] = f"{demand['id']}-{day}"
            copied['start'] += 1440 * day
            copied['end'] += 1440 * day
            demands.append(copied)
    gold = next(demand for demand in snapshot['demands'] if demand['tier'] == 'gold')
    spanning = dict(gold, id='gold-week', start=0, end=WEEK)
    demands.append(spanning)
    return snapshot, demands


def observe_starts(call, ident, sample):
    body = {'snapshot_id': ident, 'plan': sample['plan'], 'chain': START_CHAIN}
    result = call('starts', body)['result']
    return {'body': body, **result}


def observe_week(call):
    snapshot, demands = sample_week(call('example'))
    snapshot['demands'] = demands
    ident = call('topologies', snapshot)['id']
    plan = {'name': '七日窄窗口', 'window': {'start': 0, 'end': WEEK}, 'orders': [], 'bindings': []}
    steps = [{'span': 'fm', 'cap': 0, 'minutes': 60},
             {'span': 'ei', 'cap': 0, 'minutes': 60}]
    chain = {'steps': steps, 'gaps': [0]}
    result = call('starts', {'snapshot_id': ident, 'plan': plan, 'chain': chain})['result']
    return {'ident': ident, 'plan': plan, 'steps': steps, **result}


def replay_minutes(call, ident, plan, steps, start):
    """Run one chain start through the ordinary rehearsal endpoint."""
    orders = []
    offset = 0
    for index, step in enumerate(steps):
        orders.append({'id': f'candidate-{index + 1}', 'name': f'candidate-{index + 1}',
                       'span': step['span'], 'cap': step['cap'],
                       'start': start + offset, 'end': start + offset + step['minutes']})
        offset += step['minutes'] + (step['gap'] if 'gap' in step else 0)
    result = call('rehearse', {'snapshot_id': ident, 'plan': {**plan, 'orders': orders}})['result']
    credits = {'gold': 0, 'rerouted': 0, 'blocked': 0}
    for row in result['slices']:
        minutes = row['end'] - row['start']
        before = {ticket['id']: ticket for ticket in row['baseline']['tickets']}
        for ticket in row['rehearsal']['tickets']:
            old = before[ticket['id']]
            if old['status'] == 'routed' and ticket['status'] == 'blocked':
                credits['blocked'] += minutes
                if ticket['tier'] == 'gold':
                    credits['gold'] += minutes
        for change in row['changes']:
            if change['kind'] == 'rerouted':
                credits['rerouted'] += minutes
    return credits


def _week_exact(call, week):
    """Brute-force the two reported minutes through the ordinary rehearsal endpoint."""
    def replay(start):
        return replay_minutes(call, week['ident'], week['plan'], week['steps'], start)
    earliest = replay(week['earliest']['start'])
    wait = replay(week['wait_limited']['start'])
    require(earliest['gold'] == 0 and earliest['rerouted'] == week['earliest']['rerouted'],
            '七日最早起点与逐分钟重放不一致')
    require(wait['rerouted'] == week['wait_limited']['rerouted'], '七日等待内最优起点与逐分钟重放不一致')
    return earliest['rerouted'], wait['rerouted']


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
    elif name == 'starts':
        outcome = observe_starts(call, ident, sample)
        require(outcome['earliest']['gold'] == 0, '最早起点不应丢失金级业务')
        require(outcome['wait_limited']['rerouted'] <= outcome['earliest']['rerouted'], '等待内改道分钟不应高于最早起点')
        require(outcome['wait_limited']['start'] <= outcome['earliest']['start'] + outcome['wait'], '第二个起点必须在等待上限内')
        require(outcome['replays'] < outcome['range']['end'] - outcome['range']['start'] + 1, '跨窗口应避免逐分钟重算')
        require(outcome['cache_hits'] > outcome['replays'], '相同形状的切片应复用重放结果')
        explained = call('starts', outcome['body'])['explain']
        chosen = next(row for row in explained if row['start'] == outcome['wait_limited']['start'])
        require(chosen['start_events'] == [], '选中起点本身不应落在事件分钟上')
        require(any(crossing['object'] == 'east-return' and crossing['step'] == 2
                    for crossing in chosen['crossings']), '第二步应跨过回程采样的业务起点')
        require(len(chosen['neighbours']) == 2, '需同时解释前后两个落选分钟')
        for neighbour in chosen['neighbours']:
            require(neighbour['delta_gold'] == 0 and neighbour['delta_blocked'] == 0
                    and neighbour['delta_rerouted'] > 0, '落选邻分钟应只因改道分钟更多而落后')
        week = observe_week(call)
        span = week['range']['end'] - week['range']['start'] + 1
        require(span > 9000 and week['replays'] < 900, '七日窗口不能逐分钟重算')
        require(week['pieces'] > 20, '七日窗口应按断裂分钟切成多段')
        require(week['earliest']['gold'] == 0, '七日窗口的最早安全起点必须不丢金级')
        expected = _week_exact(call, week)
        require((week['earliest']['rerouted'], week['wait_limited']['rerouted']) == expected, '七日窗口的线性速算必须与逐分钟重放一致')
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


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline', 'starts', 'seal', 'evidence', 'verify', 'revision')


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
