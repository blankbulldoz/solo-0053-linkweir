import argparse
import json
from pathlib import Path

from .application import Workbench
from .vault.folder import FolderVault
from .web.server import create_server


def run_expansion_file(path):
    """命令行入口：对自包含的增容提案文件（snapshot+plan+expansion）输出选案报告。"""
    from .domain.plan import read_plan
    from .domain.proposal import read_proposal
    from .domain.snapshot import read_snapshot
    from .engine.expansion import analyze

    data = json.loads(Path(path).read_text(encoding='utf-8'))
    snapshot = read_snapshot(data['snapshot'])
    plan = read_plan(data['plan'], snapshot)
    proposal = read_proposal(data['expansion'], snapshot)
    result = analyze(snapshot, plan, proposal)
    unit = result['cost_unit']

    print(f"增容提案 · {result['proposal_name']}")
    print(f"预算 {result['budget']} {unit} · 候选 {result['counts']['candidates']} 条 · "
          f"枚举 {result['counts']['combos_total']} 组合 / 预算内评估 {result['counts']['evaluated']} 组"
          + ('（搜索已达有界上限，结果可能不完整）' if result['counts']['truncated'] else ''))
    print(f"金级阻断需求分钟：基线 {result['baseline']['gold_blocked_minutes']} → "
          f"最优 {result['best_gold_minutes']}（压低 {result['gold_improvement_minutes']} 分钟）")
    print('同效权衡前沿（费用 / 新增改道分钟）：')
    for index, option in enumerate(result['tradeoff_frontier'], 1):
        levels = '，'.join(f'{span}={tier}' for span, tier in sorted(option['selection'].items())) or '不升级'
        print(f"  {index}. {option['cost']:>8} {unit} | 改道 {option['reroute_minutes']:>4} 分钟"
              f" | 连带阻断 {option['new_blocked_minutes']:>3} 分钟 | {levels}")
    frontier_tiers = {(span_id, tier_id) for option in result['tradeoff_frontier']
                      for span_id, tier_id in option['selection'].items()}
    zero_solo_joint = [
        f"{row['span']} {row['tier']}" for row in result['solo_effects']
        if row['benefit_minutes'] == 0 and (row['span'], row['tier']) in frontier_tiers
    ]
    if zero_solo_joint:
        print('单线收益为零但属于同效前沿联合提案的档位：' + '、'.join(zero_solo_joint))
    wants = [item for item in result['price_jumps'] if item['recommend_expand_search']]
    if wants:
        print('采购价位跳变 · 需要扩大候选搜索：')
        for item in wants:
            print(f"  - {item['span_label']}：{item['from_tier']['id'] or '现容量'}→{item['to_tier']['id']} "
                  f"边际单价 ×{item['jump_ratio']}；建议补 {item['suggested_tier']['capacity']} Mbps 中间档"
                  f"（费用示意 {item['suggested_tier']['cost_hint']}）")
    else:
        print('采购价位跳变：当前离散档位无需扩大搜索（或跳变位于时延不合格路线）。')
    return result


def main():
    parser = argparse.ArgumentParser(description='启动堰径网络检修预演工作台')
    parser.add_argument('--port', type=int, default=8873)
    parser.add_argument('--store', type=Path, default=Path('.linkweir-vault'))
    parser.add_argument('--check', metavar='WORKFLOW')
    parser.add_argument('--expand', metavar='PROPOSAL-FILE',
                        help='直接运行自包含增容提案 JSON（含 snapshot、plan、expansion）并打印选案报告')
    args = parser.parse_args()
    if args.check:
        from .workflow import check
        check(args.check)
        return
    if args.expand:
        run_expansion_file(args.expand)
        return
    with create_server('127.0.0.1', args.port, Workbench(FolderVault(args.store))) as server:
        print(f'堰径 · http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
