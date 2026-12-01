"""成对通路票值班报告：逐票判定、逐段余量与两种视角对照。"""


def _line(char='=', width=78):
    return char * width


def render_report(snapshot, plan, result):
    lines = []
    first = result['slices'][0]
    lines.append(_line())
    lines.append(f"成对通路票值班报告 · 视角：{result['view_label']}（{result['view']}）")
    lines.append(f"拓扑：{snapshot['name']}　草案：{plan['name']}　窗口：{result['window']['start']}–{result['window']['end']} 分钟")
    lines.append(_line('-'))
    lines.append('一、维护限额')
    if plan['orders']:
        for order in plan['orders']:
            lines.append(f"  {order['id']} 线路 {order['span']} 限额 {order['cap']} Mbps"
                         f"（{order['start']}–{order['end']}）：{order['name']}")
    else:
        lines.append('  无')
    lines.append('')
    lines.append('二、通路组与两程时延')
    topology = {span['id']: span for span in snapshot['spans']}
    for corridor in snapshot['corridors']:
        out_path = corridor['segments']
        out_delay = sum(topology[span]['delay'] for span in out_path)
        # 回程路径从任一评估过该组的票里取，保证显式回程段也能展示
        back_path = None
        for ticket in first['tickets']:
            for candidate in ticket.get('candidates', []):
                if candidate['corridor'] == corridor['id']:
                    back_path = candidate['back_path']
                    break
            if back_path:
                break
        back_delay = sum(topology[span]['delay'] for span in back_path) if back_path else 0
        risks = sorted({risk for span in out_path for risk in topology[span]['risks']})
        lines.append(f"  {corridor['id']}: 去 {'→'.join(out_path)}（{out_delay}ms） / "
                     f"回 {'→'.join(back_path or [])}（{back_delay}ms） 总 {out_delay + back_delay}ms "
                     f"较差 {max(out_delay, back_delay)}ms 风险组 {','.join(risks)}")
    lines.append('')
    lines.append('三、业务逐票判定（按等级与 ID 顺序）')
    for ticket in first['tickets']:
        if ticket.get('kind') == 'pair':
            lines.append(_line('.'))
            lines.append(f"  [{ticket['status']}] {ticket['id']}（{ticket['tier']}，成对）"
                         + (f" → 选中 {ticket['corridor']}" if ticket['status'] == 'routed'
                            else f" 原因 {ticket['reason']}"))
            lines.append(f"    去向 {ticket['out_rate']}Mbps/上限 {ticket['out_limit']}ms；"
                         f"回程 {ticket['back_rate']}Mbps/上限 {ticket['back_limit']}ms"
                         + ("（固定通路组）" if ticket['fixed'] else ''))
            if ticket['status'] == 'routed':
                lines.append(f"    去程 {'→'.join(ticket['out_path'])} 延迟 {ticket['out_delay']}ms；"
                             f"回程 {'→'.join(ticket['back_path'])} 延迟 {ticket['back_delay']}ms")
                lines.append(f"    两程总延迟 {ticket['total_delay']}ms，较差一程 {ticket['worst_delay']}ms，"
                             f"承载后最小余量 {ticket['headroom']}Mbps")
            if ticket.get('reclaimed'):
                total = sum(item['rate'] for item in ticket['reclaimed'])
                detail = ', '.join(f"{item['span']} {item['rate']}Mbps" for item in ticket['reclaimed'])
                lines.append(f"    失败回收：两程预留余量全部归还，共 {total}Mbps（{detail}）")
            if ticket.get('reclaimed_other_groups'):
                detail = ', '.join(f"{item['span']} {item['rate']}Mbps"
                                   for item in ticket['reclaimed_other_groups'])
                lines.append(f"    其它合格组预留已归还：{detail}")
            lines.append('    各组逐段判定：')
            for candidate in ticket['candidates']:
                mark = '合格' if candidate['feasible'] else f"不合格({candidate['reason']})"
                lines.append(f"      {candidate['corridor']}: {mark} "
                             f"总 {candidate['total_delay']}ms / 较差 {candidate['worst_delay']}ms")
                for check in candidate['checks']:
                    lines.append(f"        段 {check['segment']}: 去 {check['out_span']} 余量 {check['out_available']}"
                                 f" 需 {check['out_rate']} [{'够' if check['out_ok'] else '缺'}]｜"
                                 f"回 {check['back_span']} 余量 {check['back_available']} "
                                 f"需 {check['back_rate']} [{'够' if check['back_ok'] else '缺'}]")
        else:
            lines.append(_line('.'))
            if ticket['status'] == 'routed':
                lines.append(f"  [routed] {ticket['id']}（{ticket['tier']}，单向）→ "
                             f"{'→'.join(ticket['path'])} 延迟 {ticket['delay']}ms "
                             f"承载后最小余量 {ticket['headroom']}Mbps")
            else:
                extra = f" 限额段 {','.join(ticket.get('limiters', []))}" if ticket.get('limiters') else ''
                lines.append(f"  [blocked] {ticket['id']}（{ticket['tier']}，单向）原因 {ticket['reason']}{extra}")
    lines.append('')
    lines.append('四、各物理段最终容量（成对扣量 + 单向扣量之后）')
    lines.append(f"  {'线路':<6}{'容量':>7}{'已用':>7}{'剩余':>7}  维护作业")
    for ident, row in sorted(first['links'].items()):
        orders = ','.join(row['orders']) if row['orders'] else '-'
        lines.append(f"  {ident:<6}{row['cap']:>7}{row['used']:>7}{row['remaining']:>7}  {orders}")
    lines.append(_line())
    return '\n'.join(lines)
