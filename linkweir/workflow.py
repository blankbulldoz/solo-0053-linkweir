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

WITHDRAW_EXAMPLE = Path(__file__).resolve().parent.parent / 'examples' / 'strait-withdraw.json'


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
    elif name == 'withdraw':
        scenario = json.loads(WITHDRAW_EXAMPLE.read_bytes())
        variant = call('example/strait-withdraw')
        require(variant['plan']['orders'] and len(variant['plan']['orders']) == 13, '撤单改例应随示例入口提供 13 项在场作业')
        wid = call('topologies', scenario['snapshot'])['id']
        body = {'snapshot_id': wid, 'plan': scenario['plan']}
        rehearsal = call('rehearse', body)['result']
        segment = next(row for row in rehearsal['slices'] if row['start'] == 55)
        require(segment['end'] == 75, '撤单试算改例的目标段应为 55–75')
        current = next(t for t in segment['rehearsal']['tickets'] if t['id'] == 'shore-sync')
        require(current['status'] == 'blocked' and set(current['limiters']) == {'me', 'ei'}, '目标票应在 55–75 段被 me/ei 共同阻断')

        trial = call('withdraw-trial', {**body, 'segment_start': 55, 'demand_id': 'shore-sync'})['trial']
        require(trial['minimum'] == 2, f"最小撤回数应为 2，实际 {trial['minimum']}")
        sets = {tuple(sorted(s['orders'])) for s in trial['sets']}
        require(sets == {('wo-east-ei', 'wo-me-spur'), ('wo-east-ei', 'wo-south-mi')},
                f"最小集合应为两个双撤回集合，实际 {sorted(sets)}")
        require(all(s['restored'] and s['target']['status'] == 'routed' for s in trial['sets']), '每个返回集合都必须确实恢复目标')
        by_set = {tuple(sorted(s['orders'])): s for s in trial['sets']}
        require(by_set[('wo-east-ei', 'wo-south-mi')]['target']['path'] == ['mi', 'ie', 'ei'], '南岸集合应经 mi-ie-ei 恢复')
        require(by_set[('wo-east-ei', 'wo-me-spur')]['target']['path'] == ['me', 'ei'], '支线集合应经 me-ei 恢复')

        prune = trial['pruning']
        require(prune['candidate_total'] == 13 and prune['relevant_count'] == 5 and prune['distant_count'] == 8,
                '应识别 5 个闭包相关作业与 8 个远溪作业')
        require(prune['naive_replays'] == 92 and prune['performed_replays'] == 16 and prune['saved_replays'] == 76,
                f"剪枝复跑统计不符：{prune['naive_replays']}/{prune['performed_replays']}/{prune['saved_replays']}")
        require(len(prune['distant_orders']) == 8 and all(o['span'].startswith('rg') for o in prune['distant_orders']),
                '被剪枝作业应全部位于远溪支线')
        cert = trial['certification']
        require(cert and cert['match'] and cert['full_replays'] == 92, '小规模场景必须通过全候选交叉核验')

        trap = next(p for p in trial['singleton_probes'] if p['orders'] == ['wo-fna-tight'])
        require(trap['reroute_trap'] and not trap['restored'], '撤回紧限 fn-a 作业应构成高等级改道陷阱且目标仍阻断')
        gold_effect = next(e for e in trap['high_priority_effects'] if e['id'] == 'gold-pulse')
        require(gold_effect['to_path'] == ['fn-a', 'ns', 'se', 'ei'] and gold_effect['after_status'] == 'routed',
                '陷阱动作应释放 gold-pulse 改道 fn-a-ns-se-ei')

        trap_eval = call('withdraw-evaluate', {**body, 'segment_start': 55, 'demand_id': 'shore-sync',
                                               'orders': ['wo-fna-tight']})['evaluation']
        require(trap_eval['restored'] is False and trap_eval['target_after']['status'] == 'blocked', '逐集合回查陷阱应仍为阻断')
        gold_after = next(t for t in trap_eval['replay']['tickets'] if t['id'] == 'gold-pulse')
        require(gold_after['path'] == ['fn-a', 'ns', 'se', 'ei'], '回查重放的高等级路径须与试算一致')
        for orders in (['wo-south-mi', 'wo-east-ei'], ['wo-me-spur', 'wo-east-ei']):
            checked = call('withdraw-evaluate', {**body, 'segment_start': 55, 'demand_id': 'shore-sync',
                                                  'orders': orders})['evaluation']
            require(checked['restored'], f"集合 {orders} 回查必须恢复目标")

        # 白名单收窄：只允许 fn-a 两项时不存在最小解，且剪枝报告只含这两个候选。
        narrow = call('withdraw-trial', {**body, 'segment_start': 55, 'demand_id': 'shore-sync',
                                          'order_ids': ['wo-fna-tight', 'wo-fna-loose']})['trial']
        require(narrow['minimum'] is None and narrow['sets'] == [], '只撤回 fn-a 两项不能恢复目标')
        require(narrow['pruning']['candidate_total'] == 2 and narrow['pruning']['distant_count'] == 0,
                '白名单即候选全集，剪枝统计应随输入变化')

        # 输入边界与错误码。
        call('withdraw-trial', {**body, 'segment_start': 60, 'demand_id': 'shore-sync'}, expect=400)
        call('withdraw-trial', {**body, 'segment_start': 55, 'demand_id': 'missing'}, expect=400)
        call('withdraw-trial', {**body, 'segment_start': 55, 'demand_id': 'shore-sync',
                                 'order_ids': ['wo-ghost']}, expect=400)
        call('withdraw-evaluate', {**body, 'segment_start': 55, 'demand_id': 'shore-sync'}, expect=400)
    else:
        raise ValueError(f'未知工作流 {name}')


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline', 'seal', 'evidence', 'verify', 'revision', 'withdraw')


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
                        html = homepage.read()
                        require('检修窗口预演'.encode() in html, '应提供 HTML 工作台')
                        require('撤单试算'.encode() in html and b'id="withdraw"' in html
                                and b'id="load-withdraw-case"' in html, '工作台应提供撤单试算对话框与案例入口')
                        require(b'/static/withdraw.css' in html, '撤单试算样式应随页面加载')
                    with urlopen(base + 'static/withdraw.js', timeout=5) as asset:
                        require(asset.status == 200 and b'withdraw-trial' in asset.read(),
                                '撤单试算模块应可由静态入口加载')
                    observe(workflow, call, vault)
                finally:
                    server.shutdown()
                    thread.join()
        print(f'OK {workflow}')
