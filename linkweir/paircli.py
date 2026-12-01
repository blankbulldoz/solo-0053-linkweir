"""成对通路票命令行入口：加载示例或指定档案，按两种值班视角输出对照报告。"""
import json
from pathlib import Path

from .domain.plan import read_plan
from .domain.snapshot import read_snapshot
from .domain.validation import InputError
from .engine.pairsimulation import pair_simulation
from .engine.report import render_report
from .engine.views import VIEWS

EXAMPLE = Path(__file__).resolve().parents[1] / 'examples' / 'pair-corridor.json'


def load_case(path=None):
    source = Path(path) if path else EXAMPLE
    payload = json.loads(source.read_text(encoding='utf-8'))
    snapshot = read_snapshot(payload['snapshot'])
    plan = read_plan(payload['plan'], snapshot)
    return snapshot, plan


def run(path=None, view_key='total_latency'):
    snapshot, plan = load_case(path)
    result = pair_simulation(snapshot, plan, view_key)
    return snapshot, plan, result


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description='成对通路票值班报告')
    parser.add_argument('--case', help='成对票案例 JSON 路径（默认内置示例）')
    parser.add_argument('--view', choices=sorted(VIEWS), default='total_latency',
                        help='值班视角：total_latency 两程总延迟优先，worst_leg 较差一程优先')
    parser.add_argument('--json', action='store_true', help='输出机器可读 JSON 而非文本报告')
    args = parser.parse_args(argv)
    try:
        snapshot, plan, result = run(args.case, args.view)
    except (InputError, FileNotFoundError, json.JSONDecodeError) as exc:
        raise SystemExit(f'输入无效：{exc}')
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render_report(snapshot, plan, result))
