"""夜班编排报告的中文终端渲染（交接与 CLI 使用）。"""
from .planner import EARLY, RECONNECT


def _line(char='-', width=72):
    return char * width


def _plan_block(plan):
    if plan is None:
        return ['  （无可行排法）']
    m = plan['metrics']
    lines = [
        f"  方案 {plan['id']} · {_style_label(plan['style'])}",
        f"    完成 {m['completion_min']} 分钟（窗口 {m['start']}–{m['finish']}）｜"
        f"连接段 {m['run_count']}（重开 {m['reopen_count']} 次）｜"
        f"传输 {m['delivered_units']} 单位 ≈ {m['delivered_mb']:.0f} MB",
        f"    活跃 {m['active_minutes']} 分钟｜暂停合计 {m['pause_minutes']} 分钟｜"
        f"最大单段暂停 {m['max_pause_observed']} 分钟｜速率档分钟 {m['tier_minutes']}",
    ]
    for run in plan['runs']:
        lines.append(
            f"    #{run['seq']:>2} {run['start']:>3}–{run['end']:<3} "
            f"{run['tier']:>3} Mbps × {run['duration_min']:>3} min = {run['units']:>5} 单位 "
            f"[{run['role']:<7}] {run['route_id']}：{'→'.join(run['path'])}"
        )
    if not plan['validation']['ok']:
        for violation in plan['validation']['violations']:
            lines.append(f"    ✗ {violation['code']}: {violation['message']}")
    else:
        lines.append('    校验：容量 / 时延 / 暂停上限 / 时限 / 总量全部通过')
    return lines


def _style_label(style):
    return {
        'full_rate_first': '少数时段满档优先',
        'low_rate_consolidated': '更多分钟低速铺开（最少段）',
        'fewest_reconnects_all_tiers': '全档最少连接段',
        'naive_total_idle_gap_pack': '直觉排法：总量空档打包',
        'naive_max_idle_route': '直觉排法：最大空闲路线',
    }.get(style, style)


def render_report_text(report, objective=EARLY):
    """把报告渲染为适合终端与交接说明的中文文本。"""
    objective_arg = objective if objective in (EARLY, RECONNECT) else EARLY
    doc = report['input_document']
    transfer = doc['transfer']
    agg = report['aggregate']
    out = []
    out.append('=' * 78)
    out.append(f"堰径 Linkweir · 夜班后台传输编排报告 —— {report['input_document']['name']}")
    out.append('=' * 78)
    out.append(
        f"任务 {transfer['id']} {transfer['name']}：{transfer['source']} → {transfer['target']}｜"
        f"总量 {transfer['volume_mb']} MB（需 {transfer['required_units']} Mbps·min）"
    )
    out.append(
        f"最早开跑 {transfer['earliest_start']} 分钟｜最后完成 ≤ {transfer['latest_finish']} 分钟｜"
        f"速率档 {transfer['rate_tiers']} Mbps｜最长暂停 {transfer['max_pause_minutes']} 分钟｜"
        f"时延预算 {transfer['delay_limit_ms']} ms"
    )
    out.append('')
    out.append('一、总量视角的空闲核算（在线业务承载 + 检修限额之后）')
    out.append(
        f"  规划跨度 {agg['planning_minutes']} 分钟；所需 {agg['required_units']} 单位。"
    )
    if agg['primary_bottleneck_idle_units'] is not None:
        out.append(f"  主用路线逐分钟瓶颈空闲合计：{agg['primary_bottleneck_idle_units']} 单位")
    if agg['backup_bottleneck_idle_units'] is not None:
        out.append(f"  备用路线逐分钟瓶颈空闲合计：{agg['backup_bottleneck_idle_units']} 单位")
    out.append(f"  全部有向线路空闲之和（重复计数，仅作上界）：{agg['sum_edge_idle_units']} 单位")
    out.append('  → 总量上界充足不代表具体排法成立：还要过暂停上限与端到端时延两关。')
    out.append('')
    out.append('二、路线核查（时延为端到端毫秒，容量窗口为逐分钟余量）')
    for route in report['routes']:
        flag = 'OK ' if route['delay_ok'] else '时延超限'
        windows = '；'.join(
            f"{tier}Mbps 窗口 {windows}" for tier, windows in route['tier_windows'].items()
        )
        out.append(
            f"  [{flag}] {route['id']} ({route['role']}/{route['source_kind']}) "
            f"时延 {route['delay_ms']}/{route['delay_limit_ms']} ms｜"
            f"路径 {'→'.join(route['path'])}"
        )
        out.append(f"         逐段时延：" + '，'.join(
            f"{seg['span']} +{seg['delay_ms']}(累计{seg['cumulative_delay_ms']})"
            for seg in route['segments']))
        out.append(f"         {windows}")
    out.append('')
    out.append('三、两类排法对照')
    out.append('  A. 满档少段（少数时段跑满，优先较早完成）')
    out.extend(_plan_block(report['plans']['burst']))
    out.append('')
    out.append('  B. 低速铺开（更多分钟时段低速传输，优先较少重开连接）')
    out.extend(_plan_block(report['plans']['spread']))
    out.append('')
    out.append('四、被规则否决的直觉方案（失败可复算）')
    if not report['rejected_candidates']:
        out.append('  （无）')
    for plan in report['rejected_candidates']:
        out.append(f"  ✗ {plan['id']}（{_style_label(plan['style'])}）")
        for violation in plan['validation']['violations']:
            out.append(f"      - [{violation['code']}] {violation['message']}")
            if violation['code'] == 'pause_exceeded':
                out.append(f"        暂停区间 [{violation['from_end']}, {violation['to_start']}) "
                           f"= {violation['pause_minutes']} 分钟 > 上限 {violation['limit_minutes']}")
            if violation['code'] == 'route_latency':
                worst = violation.get('worst_segment')
                if worst:
                    out.append(f"        最慢段 {worst['span']} 单段 {worst['delay_ms']}ms；"
                               f"全程累计 {violation['delay_ms']}ms > 预算 {violation['limit_ms']}ms")
    out.append('')
    out.append('五、按用户目标的推荐')
    for objective, key in ((EARLY, EARLY), (RECONNECT, RECONNECT)):
        rec = report['recommendation'].get(key)
        if rec:
            mark = '  ★ 用户当前目标' if objective == objective_arg else ''
            out.append(f"  · {rec['label']}（{objective}）→ {rec['plan_id']}：{rec['summary']}{mark}")
    out.append('')
    out.append('六、核算明细（逐段台账）')
    out.append('  plan / # / 区间 / 速率 / 时长 / 交付单位 / 路线')
    for row in report['accounting']['run_ledger']:
        out.append(
            f"  {row['plan_id']:<28} #{row['seq']:>2} {row['start']:>3}–{row['end']:<3} "
            f"{row['tier']:>3} Mbps {row['duration_min']:>3} min {row['units']:>5}  "
            f"{'→'.join(row['path'])}"
        )
    out.append('')
    out.append('  在线业务状态与夜班占用的逐切片对照见 JSON 报告 online_view 与 '
               'accounting.link_slices（每段 cap / online_used / night_peak / 余量）。')
    out.append('=' * 78)
    return '\n'.join(out)
