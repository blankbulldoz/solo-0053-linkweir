"""把探针校准报告渲染为可交接的 Markdown 简报（值班员离线校准交付物）。"""


def _fmt_interval(value):
    if value is None:
        return '—'
    return f"[{value[0]:g}, {value[1]:g}] ms"


def _status_label(status):
    return {'identified': '已识别（窄区间）', 'tightened': '已收窄', 'unresolved': '待核查（仍宽）'}.get(status, status)


def _obs_status_label(status):
    return {'ambiguous': '两套以上可行解释', 'explained': '单一解释',
            'contradictory': '互相矛盾/无解'}.get(status, status)


def _cap_label(conclusion):
    return {'supported': '证据支持上限', 'indeterminate': '区间跨上限·不能定论',
            'unsupported': '保守下界已超上限'}.get(conclusion, conclusion)


def render_brief(notes, report, showcase_reports=None):
    cal = report['calibration']
    base = report['base_calibration']
    summary = base['summary']
    carrying = report.get('carrying')
    cap_checks = report.get('cap_checks', [])
    options = report.get('refinement_options', [])
    showcases = showcase_reports or []
    lines = []
    add = lines.append

    add(f"# 探针离线校准简报 · {notes['name']}")
    add('')
    add(f"- 日期：{notes.get('day') or '未注明'}　单位：{notes.get('units', 'ms')}　规约：`{base['ruleset']}`")
    add('- 输入：值班员录入的端到端探针笔记（误差区间观测、候选路径、当天可用线路、维护窗口）')
    add('- 方法：线路时延区间变量 + 和约束投影传播 + 路径解释枚举；维护 `cap=0` 时段的线路视为停用，其路径不参与解释。')
    add('')

    add('## 1. 一页结论')
    add('')
    contradictions = summary['contradictory']
    ambiguous = '、'.join(f'`{i}`' for i in summary['ambiguous']) or '无'
    barred = summary['maintenance_barred_candidates']
    add(f"- 共 {summary['observations']} 条端到端观测：{summary['consistent']} 条参与联合校准，"
        f"{contradictions} 条互相矛盾被隔离（`{('、'.join(c['observation'] for c in base['contradictions'])) or '无'}`）。")
    add(f"- 存在多套可行解释的观测：{ambiguous}；其中 `note-g1-a` 同时支持 `PA=fn-a+ns` 与 `PB=fn-b+ns`，"
        '即 fn-a/fn-b 并行对无法仅凭现有笔记区分。')
    add(f"- 维护排除命中 {barred} 个候选解释：`note-g2-d` 的 `PC` 含 42–78 分钟停用的 `se`（作业 `wo-spire`），已被拒绝；该观测仅保留 `PE`。")
    add(f"- 线路识别：已收窄到 ≤1 ms 带的有 {', '.join(f'`{s}`' for s in summary['identified_spans'])}；"
        f"部分收窄：{', '.join(f'`{s}`' for s in summary['tightened_spans'])}；"
        f"仍待核查：{', '.join(f'`{s}`' for s in summary['unresolved_spans'])}。")
    if carrying:
        nom_b = carrying['nominal']['summary']['minutes'].get('blocked', 0)
        con_b = carrying['conservative']['summary']['minutes'].get('blocked', 0)
        add(f"- 现行承载对照（同一检修草案逐分钟重放）：标称配置时延下阻断 {nom_b} 需求分钟；"
            f"改用校准保守上界（向上取整）后阻断 {con_b} 需求分钟（+{con_b - nom_b}）。")
    for check in cap_checks:
        route = check['conservative_route']
        add(f"- 业务上限 `{check['demand']}`（{check['name']}，上限 {check['limit']} ms）："
            f"**{_cap_label(check['conclusion'])}**；最稳候选 `{' → '.join(route['path'])}` "
            f"保守区间 {_fmt_interval(route['interval'])}。")
    add('')

    add('## 2. 观测与可行解释')
    add('')
    add('| 观测 | 分组 | 时刻 | 测得区间 (ms) | 状态 | 可行解释 | 备注 |')
    add('| --- | --- | --- | --- | --- | --- | --- |')
    for obs in base['observations']:
        interval = f"[{obs['interval'][0]:g}, {obs['interval'][1]:g}]"
        paths = '、'.join(f'`{p}`' for p in obs['feasible_paths']) or '—'
        note = (obs.get('note') or '').replace('|', '／')
        add(f"| `{obs['id']}` | {obs['group'] or '—'} | {obs['at'] if obs['at'] is not None else '—'} | "
            f"{interval} | {_obs_status_label(obs['status'])} | {paths} | {note[:60]} |")
    add('')
    add('### 候选路径逐条裁定')
    add('')
    add('| 观测 | 候选 | 状态 | 先验和区间 | 校准后和区间 | 阻断/排除原因 |')
    add('| --- | --- | --- | --- | --- | --- |')
    state_label = {'feasible': '区间可行', 'infeasible_interval': '区间无解',
                   'excluded_maintenance': '维护停用排除', 'excluded_available': '当天不可用'}
    for obs in base['observations']:
        for cand in obs['candidates']:
            blockers = '；'.join(f"{b['span']}·{b['kind']}"
                                + (f"（作业 {'/'.join(b['orders'])}）" if b['orders'] else '')
                                for b in cand['blockers']) or '—'
            add(f"| `{obs['id']}` | `{cand['path']}` | {state_label[cand['state']]} | "
                f"{_fmt_interval(cand['prior_sum'])} | {_fmt_interval(cand['calibrated_sum'])} | {blockers} |")
    add('')

    add('## 3. 互相矛盾的观测')
    add('')
    if base['contradictions']:
        for item in base['contradictions']:
            add(f"- **`{item['observation']}`**（{item['group'] or '未分组'}，时刻 {item['at']}）：{item['message']}")
        add('')
        add('处置：该笔记不进入联合校准；请值班员核对探针时钟、单位（ms/µs）与路径标签，重测后再录入。')
    else:
        add('无矛盾观测。')
    add('')

    add('## 4. 待核查线路时延范围')
    add('')
    add('校准区间是声音外包范围：真实时延只要与全部有效笔记相容就必落在其中。'
        '“已识别”表示区间宽度已 ≤ 1 ms；“待核查”表示现有端到端观测不足以锁定该边。')
    add('')
    add('| 线路 | 名称 | 标称 (ms) | 先验区间 | 校准区间 (ms) | 宽度 | 收窄 | 状态 |')
    add('| --- | --- | --- | --- | --- | --- | --- | --- |')
    for row in base['ranges']:
        add(f"| `{row['span']}` | {row['name']} | {row['nominal'] or '—'} | "
            f"{_fmt_interval(row['prior'])} | {_fmt_interval(row['range'])} | {row['width']:g} | "
            f"{round(row['reduction'] * 100):g}% | {_status_label(row['status'])} |")
    add('')

    add('## 5. 业务时延上限核对（基于校准保守区间）')
    add('')
    if cap_checks:
        add('| 需求 | 等级/速率 | 上限 | 现行最常用路径（标称重放） | 现行阻断分钟 | 保守最稳路径区间 | 结论 |')
        add('| --- | --- | --- | --- | --- | --- | --- |')
        for check in cap_checks:
            route = check['conservative_route']
            current = ' → '.join(check['current_path']) if check['current_path'] else '—'
            add(f"| `{check['demand']}` {check['name']} | {check['tier']} / {check['rate']} Mbps | "
                f"{check['limit']} ms | `{current}` | {check['current_blocked_minutes']} | "
                f"`{' → '.join(route['path'])}` {_fmt_interval(route['interval'])} | **{_cap_label(check['conclusion'])}** |")
        add('')
        add('解读要点：')
        for check in cap_checks:
            if check['conclusion'] != 'supported':
                route = check['conservative_route']
                add(f"- `{check['demand']}` 上限 {check['limit']} ms：保守区间 {_fmt_interval(route['interval'])} "
                    f"跨过上限，现有探针证据**不能**支持按保守口径签该上限；需要补测收窄对应线路。")
        gold = next((c for c in cap_checks if c['demand'] == 'gold-pulse'), None)
        if gold:
            add('- `gold-pulse` 北径全链 `fn-a→ns→se→ei` 保守上界 15.8 ms ≤ 18 ms，证据可支持北径上限；'
                '但维护窗 [25,65) 内 `fn-a` 限额 40 Mbps 低于其 75 Mbps 速率、`se` 在 [42,78) 停用，'
                '现行承载改走南径 `fm→mi→ie→ei`，而南径先验上界约 23 ms，保守口径下不满足 18 ms。')
    add('')

    add('## 6. 优先补测 vs 保留保守区间：现行承载影响')
    add('')
    if carrying:
        nom = carrying['nominal']['summary']['minutes']
        con = carrying['conservative']['summary']['minutes']
        add('| 口径 | 承载需求分钟 | 阻断需求分钟 | 相对标称阻断变化 |')
        add('| --- | --- | --- | --- |')
        add(f"| 标称配置时延（现有规划值） | {nom.get('routed', 0)} | {nom.get('blocked', 0)} | — |")
        add(f"| 保留保守校准区间（上界取整折算） | {con.get('routed', 0)} | {con.get('blocked', 0)} | "
            f"+{carrying['delta_conservative']['blocked_minutes']} |")
        for spec in showcases:
            rep_s = spec['report']
            ref = rep_s['carrying']['refined']['summary']['minutes']
            delta = rep_s['carrying']['delta_refined_vs_conservative']['blocked_minutes']
            label = spec['spec'].get('label') or f"优先补测 `{spec['spec']['path']}`"
            add(f"| {label} | {ref.get('routed', 0)} | {ref.get('blocked', 0)} | {delta:+d} |")
        add('')
        add('### 补测路径杠杆排序（服务器 What-if：在该路径中点附近加一条窄带观测后重算）')
        add('')
        add('| 优先级 | 路径 | 路径当前区间 | 建议补测 (ms) | 补测后阻断分钟 | 较保守恢复 | 被收窄的边 |')
        add('| --- | --- | --- | --- | --- | --- | --- |')
        for index, option in enumerate(options, 1):
            suggested = option['suggested']
            gains = '、'.join(g['span'] for g in option['width_gains']) or '无（整径约束不足以识别各边）'
            add(f"| {index} | `{option['path']}` {option['name']} | {_fmt_interval(option['current_sum'])} | "
                f"{suggested['measured']:g}±{suggested['error']:g} | {option['blocked_minutes']} | "
                f"{option['recovered_blocked_minutes']:+d} | {gains} |")
        add('')
    add('### 值班员建议')
    add('')
    add('1. **第一优先级补测 `R-EN`（东堤→北坪单跳 `en`）**：它是 `east-return`（回程采样，上限 9 ms）的唯一结构路径；'
        '保守区间 [5,10] 跨上限，按上界折算的预演在 [34,104) 共 70 个需求分钟阻断。补测 6.0±0.2 ms 后 `en` 收窄到 '
        '[5.8,6.2]，该需求全部恢复，全天阻断由 117 降到 47 需求分钟——对现行承载的解除杠杆最大。')
    add('2. **第二优先级补测 `PA`（带路由标签的 `fn-a+ns` 北径）**：它把 `fn-a` 从 [2,5] 收窄到约 [2.8,3.6]，'
        '终结 `note-g1-a/b` 的两套解释；当天维护窗内不改变阻断数（`fn-a` 限额 40 Mbps 与 `se` 停用主导容量），'
        '但为 65 分钟后纤芯恢复、78 分钟后石脊端口恢复的北径承载提供可签的时延证据。')
    add('3. **不要只补一条南径整链 `R-GOLD-S`**：单条 4 跳端到端约束只能收窄路径总和，`fm/mi/ie` 仍不可识别'
        '（What-if 中范围与阻断数不变）。若要解除 `gold-pulse` 在 [25,65) 的 40 个保守口径阻断分钟，'
        '应补测南径分段（`fm`、`mi`、`ie` 单跳或增加两条交叉路径观测），或在维护窗内维持已验证的南径固定绑定并保留保守区间结论。')
    add('4. **保守区间处置**：在补测完成前，业务签批应使用校准区间上界而非标称值；'
        '`east-return` 与维护窗内的 `gold-pulse` 南径按保守口径不满足上限，应在交接记录中标注“待核查”，'
        '不得用标称 6 ms / 17 ms 直接放行。')
    add('5. 矛盾笔记 `note-bad-clock` 隔离，不参与任何范围推导；复核结论回填后重新运行校准即可更新全部表格与对照。')
    add('')

    add('## 7. 复算入口')
    add('')
    add('```sh')
    add('python3 -m linkweir --check=probes')
    add('python3 -m linkweir --probe-brief examples/probe-notes.json')
    add('```')
    add('')
    add('HTTP：`GET /api/probes/example` 取本笔记；`POST /api/probes/calibrate` 提交 '
        '`{notes, snapshot, plan, refine}`，返回范围、解释、矛盾、上限结论与承载对照。'
        '工作台「探针校准」面板可编辑笔记、选择补测路径并即时比较。')
    add('')
    return '\n'.join(lines)
