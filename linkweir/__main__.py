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
    parser.add_argument('--drill', nargs=argparse.REMAINDER,
                        help='风险组批量演练子命令，参数透传给 python3 -m linkweir.drill')
    args = parser.parse_args()
    if args.drill is not None:
        from .drill.demo import main as drill_main
        raise SystemExit(drill_main(args.drill))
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
