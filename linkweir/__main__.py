import argparse
import json
from pathlib import Path

from .application import Workbench
from .domain.probes import read_notebook, read_refine
from .engine.probe_brief import render_brief
from .engine.probe_calibration import analyze_probes
from .vault.folder import FolderVault
from .web.server import create_server

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TOPOLOGY = ROOT / 'examples' / 'strait.json'


def run_probe_brief(notes_path: Path, out_path: Path | None, topology_path: Path):
    raw_notes = json.loads(notes_path.read_bytes())
    notes = read_notebook(raw_notes)
    strait = json.loads(topology_path.read_bytes())
    report = analyze_probes(notes, strait['snapshot'], strait['plan'])
    showcases = []
    for spec in notes.get('showcase_refinements', []):
        refine = read_refine(spec, notes)
        refined = analyze_probes(notes, strait['snapshot'], strait['plan'], refine)
        showcases.append({'spec': spec, 'report': refined})
    markdown = render_brief(notes, report, showcases)
    if out_path:
        out_path.write_text(markdown, encoding='utf-8')
        print(f'探针简报已写入 {out_path}（{len(markdown)} 字符）')
    else:
        print(markdown)


def main():
    parser = argparse.ArgumentParser(description='启动堰径网络检修预演工作台')
    parser.add_argument('--port', type=int, default=8873)
    parser.add_argument('--store', type=Path, default=Path('.linkweir-vault'))
    parser.add_argument('--check', metavar='WORKFLOW')
    parser.add_argument('--probe-brief', type=Path, metavar='NOTES',
                        help='对探针笔记运行离线校准并输出 Markdown 简报')
    parser.add_argument('--probe-out', type=Path, metavar='FILE', help='把探针简报写入文件而非标准输出')
    parser.add_argument('--probe-topology', type=Path, default=DEFAULT_TOPOLOGY,
                        help='承载对照使用的拓扑/草案 JSON（默认 examples/strait.json）')
    args = parser.parse_args()
    if args.check:
        from .workflow import check
        check(args.check)
        return
    if args.probe_brief:
        run_probe_brief(args.probe_brief, args.probe_out, args.probe_topology)
        return
    with create_server('127.0.0.1', args.port, Workbench(FolderVault(args.store))) as server:
        print(f'堰径 · http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
