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
    elif name == 'expansion':
        lab = call('expansion/example')
        require({'snapshot', 'plan', 'expansion'} <= set(lab), '增容演练样例必须自包含拓扑、原草案与提案')
        proposal = lab['expansion']
        require(3 <= len(proposal['candidates']) <= 8, '候选线路必须为 3–8 条')
        body = {'snapshot': lab['snapshot'], 'plan': lab['plan'], 'expansion': proposal}
        result = call('expansion/analyze', body)
        require(result['baseline']['gold_blocked_minutes'] == 180, '演练基线金级阻断应为 180 分钟')
        require(result['best_gold_minutes'] == 0 and result['gold_improvement_minutes'] == 180,
                '串联对同时增容必须把金级阻断压到 0')
        # 两条串联线路各自的每一档单独增容都必须完全无效（互补性）。
        solo = {(row['span'], row['tier']): row for row in result['solo_effects']}
        for span_id in ('jp-w', 'jp-e'):
            candidate = next(item for item in proposal['candidates'] if item['span'] == span_id)
            for tier in candidate['tiers']:
                row = solo[(span_id, tier['id'])]
                require(row['gold_blocked_minutes'] == 180 and row['benefit_minutes'] == 0,
                        f'{span_id} 单独增容 {tier["id"]} 不应产生金级收益')
        # 更宽路线容量充足但时延不合格，任何档位都不改变金级结果。
        audit = {row['demand']: row for row in result['route_audit']}
        wide = audit['gold-joint']['latency_ineligible_route']
        require(wide == {'delay': 21, 'limit': 20, 'excess': 1,
                         'path': ['wr-a', 'wr-b', 'wr-c']}, '更宽路线必须以 21>20 ms 判定延迟不合格')
        for span_id in ('wr-a', 'wr-b', 'wr-c'):
            candidate = next(item for item in proposal['candidates'] if item['span'] == span_id)
            for tier in candidate['tiers']:
                require(solo[(span_id, tier['id'])]['benefit_minutes'] == 0,
                        f'延迟不合格宽路 {span_id} 的档位不应有金级收益')
        # 同效前沿必须给出“便宜但新增改道”与“较贵但零改道”两个权衡点。
        frontier = result['tradeoff_frontier']
        require([(o['cost'], o['reroute_minutes']) for o in frontier] == [(24000, 80), (60000, 0)],
                '金级同效前沿应为费用/改道两个权衡点')
        require(all(o['cost'] <= proposal['budget'] for o in frontier), '前沿方案必须在总预算内')
        require(result['recommended']['selection'] == {'jp-w': 'jw-100', 'jp-e': 'je-100'},
                '最低费用最优方案应是串联对 100 Mbps 档')
        # 复核端点对推荐方案与高费用零改道方案都必须独立复算一致。
        for option in frontier:
            verified = call('expansion/verify', {
                **body, 'selection': option['selection'],
                'reported': {'cost': option['cost'],
                             'gold_blocked_minutes': option['gold_blocked_minutes'],
                             'reroute_minutes': option['reroute_minutes']}})
            require(verified['verified'] and verified['reported_check']['matches'], '值班复核必须与所报收益一致')
            require(verified['metrics']['gold_blocked_minutes'] == 0, '复核重跑金级阻断必须为 0')
        # 采购价位跳变：串联对的 100→140 悬崖必须建议扩搜；宽路悬崖不得为金级目标建议扩搜。
        jumps = result['price_jumps']
        expanded = {(j['span'], j['to_tier']['id']): j for j in jumps if j['recommend_expand_search']}
        require(('jp-w', 'jw-140') in expanded and ('jp-e', 'je-140') in expanded,
                '串联对的价位跳变必须进入采购扩搜清单')
        require(all(not j['recommend_expand_search'] for j in jumps if j['span'].startswith('wr')),
                '延迟不合格宽路的价位跳变不应建议为金级目标扩大搜索')
        require(all(j['joint_required'] for j in jumps if j['span'].startswith('jp-') and j['flag'] == 'unit_price_cliff'),
                '串联对跳变应标注单线零收益的联合必需件角色')
        # 所有候选重跑必须沿用原检修限额与需求排序。
        require(result['basis']['demand_order'] == ['gold-joint', 'silver-north'], '需求必须按等级与 ID 排序')
        require([o['id'] for o in result['basis']['maintenance_orders']] == ['wo-wide'], '必须沿用原检修限额')
        require(result['basis']['slice_count'] == 5, '演练时间轴应切出 5 段')
        # 输入边界：候选不足 3 条、选择未知档位都返回 400。
        too_few = copy.deepcopy(body)
        too_few['expansion']['candidates'] = too_few['expansion']['candidates'][:2]
        call('expansion/analyze', too_few, 400)
        call('expansion/verify', {**body, 'selection': {'jp-w': 'no-such-tier'}}, 400)
        bad_span = copy.deepcopy(body)
        bad_span['expansion']['candidates'][0]['span'] = 'ghost-line'
        call('expansion/analyze', bad_span, 400)
    else:
        raise ValueError(f'未知工作流 {name}')


WORKFLOWS = ('import', 'inventory', 'maintenance', 'sweep', 'route', 'compare', 'impact', 'timeline', 'seal', 'evidence', 'verify', 'revision', 'expansion')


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
