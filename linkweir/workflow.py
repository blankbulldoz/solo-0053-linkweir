"""Bounded production HTTP walkthroughs for the sample network."""
import copy
import json
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .application import Workbench
from . import CREW_RULESET
from .vault.folder import FolderVault
from .web.server import create_server


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def observe(name, call, vault, base):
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
    elif name == 'crew':
        with urlopen(base + 'crew', timeout=10) as page:
            crew_html = page.read().decode('utf-8')
        require('班组排程' in crew_html and 'gold-pulse' in crew_html and '10080' in crew_html,
                '/crew 应提供班组排程页并说明 gold-pulse 与七天窗')
        with urlopen(base + 'static/crew.js', timeout=10) as asset:
            require(asset.status == 200 and b'crew/solve' in asset.read(), 'crew.js 必须可访问且调用排程接口')
        with urlopen(base + 'static/crew.css', timeout=10) as asset:
            require(asset.status == 200, 'crew.css 必须可访问')

        scenario = call('crew/scenario')['scenario']
        jobs = {job['id']: job for job in scenario['jobs']}
        require(len(scenario['jobs']) == 4 and set(jobs) ==
                {'jt-gold-a', 'jt-gold-b', 'jt-cut', 'jt-duct'}, '内置场景必须恰好四项指定作业')
        require(scenario['window'] == {'start': 0, 'end': 10080}, '观察窗必须是七天 10080 分钟')
        require(scenario['crew_limit'] == 2, '同时最多两组动手')
        require(len(scenario['boundaries']) == 169, '60 分钟网格应展开为 169 个已知边界点')
        gold = next(resource for resource in scenario['resources'] if resource['id'] == 'gold-pulse')
        require(gold['capacity'] == 100 and jobs['jt-gold-a']['loads']['gold-pulse'] == 60
                and jobs['jt-gold-b']['loads']['gold-pulse'] == 60, 'gold-pulse 容量 100，甲乙各占 60')
        require(jobs['jt-cut']['prerequisites'] == ['jt-gold-a', 'jt-gold-b'], '割接必须在甲乙完成后开始')

        comparison = call('crew/solve', {'scenario': scenario, 'strategy': 'compare'}, timeout=30)['comparison']
        require(comparison['delta_minutes'] == 60, '边界法 855 与分钟法 795 的差应为 60 分钟')
        boundary, minute = comparison['boundary'], comparison['minute']
        require(boundary['feasible'] and boundary['optimal'] and boundary['makespan'] == 855
                and boundary['verification']['valid'], '边界法最优排法应为 855 分钟且核验通过')
        require(minute['feasible'] and minute['optimal'] and minute['makespan'] == 795
                and minute['verification']['valid'], '分钟法最优排法应为 795 分钟且核验通过')
        scheduled = {item['id']: item for item in minute['schedule']['assignments']}
        require((scheduled['jt-gold-a']['start'], scheduled['jt-gold-a']['end']) == (0, 375), '分钟排法：甲 [0,375)')
        require((scheduled['jt-gold-b']['start'], scheduled['jt-gold-b']['end']) == (375, 660), '分钟排法：乙 [375,660) 与甲半开端点相接')
        require((scheduled['jt-cut']['start'], scheduled['jt-cut']['end']) == (660, 795), '分钟排法：割接 [660,795)')
        touches = minute['verification']['touch_events']
        require(any(touch['at'] == 375 and touch['ends'] == 'jt-gold-a' and touch['starts'] == 'jt-gold-b'
                    for touch in touches), '375 端点相接必须作为半开证据留痕')
        require(any(touch['at'] == 660 for touch in touches), '660 端点相接必须留痕')
        require(minute['verification']['peaks']['gold-pulse']['used'] <= 100
                and minute['verification']['peaks']['__crew__']['used'] <= 2, '排法峰值不得突破重叠限额')
        gold_report = next(report for report in comparison['analysis']['resources']
                           if report['id'] == 'gold-pulse')
        conflict = gold_report['pair_conflicts'][0]
        require(conflict['jobs'] == ['jt-gold-a', 'jt-gold-b'] and conflict['combined'] == 120
                and conflict['capacity'] == 100, '甲乙并行 120>100 必须形成可核查冲突证据')
        require(all(solo['safe'] for solo in gold_report['solo']), '甲乙单独运行都必须安全')
        require(minute['search']['probes'] > boundary['search']['probes'] * 100,
                '分钟法的候选证据规模应显著大于边界法')

        touching = call('crew/verify', {'scenario': scenario, 'schedule': {'assignments': [
            {'id': 'jt-gold-a', 'start': 0}, {'id': 'jt-gold-b', 'start': 375},
            {'id': 'jt-cut', 'start': 660}, {'id': 'jt-duct', 'start': 0}]}})['verification']
        require(touching['valid'], '端点相接的排法必须通过独立核验')
        overlapping = call('crew/verify', {'scenario': scenario, 'schedule': {'assignments': [
            {'id': 'jt-gold-a', 'start': 0}, {'id': 'jt-gold-b', 'start': 300},
            {'id': 'jt-cut', 'start': 660}, {'id': 'jt-duct', 'start': 0}]}})['verification']
        require(not overlapping['valid'] and any(
            violation['code'] == 'resource_capacity' and violation['resource'] == 'gold-pulse'
            and violation['start'] == 300 for violation in overlapping['violations']),
            '乙提前到 300 与甲重叠须给出 gold-pulse 超载切片')

        tiny_crew = {'name': '两组上限探针', 'window': {'start': 0, 'end': 1440}, 'crew_limit': 2,
                     'boundary_grid': 60, 'resources': [],
                     'jobs': [
                         {'id': 'c1', 'name': '班组一', 'earliest': 0, 'duration': 100, 'deadline': 1440},
                         {'id': 'c2', 'name': '班组二', 'earliest': 0, 'duration': 100, 'deadline': 1440},
                         {'id': 'c3', 'name': '班组三', 'earliest': 0, 'duration': 100, 'deadline': 1440}]}
        tiny_result = call('crew/solve', {'scenario': tiny_crew, 'strategy': 'minute'}, timeout=30)['result']
        require(tiny_result['feasible'] and tiny_result['makespan'] == 200, '三项作业两组上限应 200 分钟完工')
        require(tiny_result['verification']['peaks']['__crew__']['used'] == 2, '班组并发峰值必须恰为 2')

        tight_deadline = copy.deepcopy(scenario)
        tight_deadline['jobs'][2]['deadline'] = 500
        impossible_deadline = call('crew/solve', {'scenario': tight_deadline, 'strategy': 'minute'})['result']
        require(not impossible_deadline['feasible']
                and any(reason['code'] == 'deadline_unreachable' for reason in impossible_deadline['reasons']),
                '截止点沿前置链不可达时必须返回可核查原因')
        weak_capacity = copy.deepcopy(scenario)
        weak_capacity['resources'][0]['capacity'] = 50
        impossible_capacity = call('crew/solve', {'scenario': weak_capacity, 'strategy': 'minute'})['result']
        require(not impossible_capacity['feasible']
                and sum(reason['code'] == 'resource_capacity_below_job'
                        for reason in impossible_capacity['reasons']) == 2,
                '单作业占用超过资源容量时必须给出不可排原因')
        cyclic = copy.deepcopy(scenario)
        cyclic['jobs'][0]['prerequisites'] = ['jt-cut']
        call('crew/solve', {'scenario': cyclic, 'strategy': 'minute'}, expect=400)

        sealed = call('crew/archive', {'scenario': scenario, 'strategy': 'compare'}, 201, timeout=30)
        sid = sealed['id']
        require(len(sid) == 64 and sealed['evidence_hash'], '封存必须返回内容寻址 ID 与证据摘要')
        repeat = call('crew/archive', {'scenario': scenario, 'strategy': 'compare'}, 201, timeout=30)
        require(repeat['id'] == sid, '相同排程证据重复封存必须得到同一标识')
        require(call('crew/archive')['ids'] == [sid], '班组档案枚举应只有刚封存的一条')
        artifact = call(f'crew/archive/{sid}')
        require(artifact['kind'] == 'crew-schedule-evidence' and artifact['ruleset'] == CREW_RULESET,
                '班组档案必须携带类型与规约版本')
        verify_result = call(f'crew/archive/{sid}/verify')
        require(verify_result['verified'] and verify_result['ruleset'] == CREW_RULESET, '班组档案必须可独立复算')
        require(call(f'crew/archive/{sid}/download') == artifact, '下载档案必须与读回完全一致')
        record = json.loads(vault.file('crew', sid).read_text(encoding='utf-8'))
        record['run']['conclusion'] = 'tampered'
        vault.file('crew', sid).write_text(json.dumps(record), encoding='utf-8')
        call(f'crew/archive/{sid}/verify', expect=409)
    else:
        raise ValueError(f'未知工作流 {name}')


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline', 'seal', 'evidence', 'verify', 'revision', 'crew')


def check(name):
    for workflow in WORKFLOWS if name == 'all' else (name,):
        with TemporaryDirectory(prefix='linkweir-walkthrough-') as root:
            vault = FolderVault(root)
            with create_server('127.0.0.1', 0, Workbench(vault), quiet=True) as server:
                thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .02})
                thread.start()
                try:
                    base = f'http://127.0.0.1:{server.server_port}/'

                    def call(path, body=None, expect=None, timeout=5):
                        data = None if body is None else json.dumps(body).encode('utf-8')
                        req = Request(base + 'api/' + path, data, {'Content-Type': 'application/json'})
                        try:
                            response = urlopen(req, timeout=timeout)
                        except HTTPError as exc:
                            response = exc
                        with response:
                            status = response.status
                            result = json.load(response)
                        require(status == expect if expect else status in (200, 201), f'{path}: {status} {result.get("error", "")}')
                        return result

                    with urlopen(base, timeout=5) as homepage:
                        require('检修窗口预演'.encode() in homepage.read(), '应提供 HTML 工作台')
                    observe(workflow, call, vault, base)
                finally:
                    server.shutdown()
                    thread.join()
        print(f'OK {workflow}')
