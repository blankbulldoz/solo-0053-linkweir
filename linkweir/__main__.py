import argparse
from pathlib import Path

from .application import Workbench
from .vault.folder import FolderVault
from .web.server import create_server


def main():
    parser = argparse.ArgumentParser(description='启动堰径网络检修预演工作台')
    parser.add_argument('--port', type=int, default=8873)
    parser.add_argument('--store', type=Path, default=Path('.linkweir-vault'))
    parser.add_argument('--check', metavar='WORKFLOW')
    parser.add_argument('--pair', action='store_true', help='输出成对通路票值班报告而非启动服务')
    parser.add_argument('--pair-case', metavar='PATH', help='成对票案例 JSON 路径')
    parser.add_argument('--pair-view', choices=('total_latency', 'worst_leg'), default='total_latency')
    parser.add_argument('--pair-json', action='store_true', help='成对票报告以 JSON 输出')
    args = parser.parse_args()
    if args.pair:
        from .paircli import main as pair_main
        pair_main(['--view', args.pair_view] +
                  (['--case', args.pair_case] if args.pair_case else []) +
                  (['--json'] if args.pair_json else []))
        return
    if args.check:
        from .workflow import check
        check(args.check)
        return
    with create_server('127.0.0.1', args.port, Workbench(FolderVault(args.store))) as server:
        print(f'堰径 · http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
