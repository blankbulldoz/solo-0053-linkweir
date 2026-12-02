import argparse
import json
from pathlib import Path

from .application import Workbench
from .vault.folder import FolderVault
from .web.server import create_server


def run_nightshift(path, out=None, objective='earliest_finish'):
    from .nightshift import load_nightshift, plan_night_shift, render_report

    payload = load_nightshift(path)
    report = plan_night_shift(payload)
    text = render_report(report, objective)
    print(text)
    if out:
        target = Path(out)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n',
                           encoding='utf-8')
        print(f'\n核算报告已写入 {target}')
    if not report['feasible']:
        raise SystemExit(2)
    return report


def main():
    parser = argparse.ArgumentParser(description='启动堰径网络检修预演工作台 / 夜班传输编排')
    parser.add_argument('--port', type=int, default=8873)
    parser.add_argument('--store', type=Path, default=Path('.linkweir-vault'))
    parser.add_argument('--check', metavar='WORKFLOW')
    parser.add_argument('command', nargs='?', choices=['nightshift'],
                        help='nightshift：对 examples/nightshift.json 一类输入编排夜班传输')
    parser.add_argument('nightshift_path', nargs='?', metavar='INPUT',
                         help='夜班编排输入 JSON 路径')
    parser.add_argument('--out', help='把完整 JSON 核算报告写入该路径')
    parser.add_argument('--objective', choices=['earliest_finish', 'fewest_reconnects'],
                        default='earliest_finish', help='终端报告突出的用户目标')
    args = parser.parse_args()
    if args.check:
        from .workflow import check
        check(args.check)
        return
    if args.command == 'nightshift':
        if not args.nightshift_path:
            parser.error('nightshift 需要输入 JSON 路径，例如：python3 -m linkweir nightshift examples/nightshift.json')
        run_nightshift(args.nightshift_path, args.out, args.objective)
        return
    with create_server('127.0.0.1', args.port, Workbench(FolderVault(args.store))) as server:
        print(f'堰径 · http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
