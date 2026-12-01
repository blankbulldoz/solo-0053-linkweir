from .domain.plan import read_plan
from .domain.probes import read_notebook, read_refine
from .domain.revisions import compare_snapshots
from .domain.snapshot import read_snapshot
from .domain.validation import InputError, record
from .engine.probe_calibration import analyze_probes
from .engine.simulation import simulate
from .vault.canonical import digest
from .vault.folder import IntegrityError
from .vault.recheck import recheck
from .vault.records import checked, create


class Workbench:
    def __init__(self, vault):
        self.vault = vault

    def import_snapshot(self, payload):
        snapshot = read_snapshot(payload)
        ident = digest(snapshot)
        self.vault.write('topologies', ident, snapshot)
        return {'id': ident, 'snapshot': snapshot}

    def topology(self, ident):
        snapshot = self.vault.read('topologies', ident)
        try:
            if digest(snapshot) == ident:
                return {'id': ident, 'snapshot': snapshot}
        except (ValueError, RecursionError):
            pass
        raise IntegrityError('拓扑摘要不匹配')

    def revisions(self, left, right):
        return compare_snapshots(self.topology(left)['snapshot'], self.topology(right)['snapshot'])

    def draft(self, payload):
        data = record(payload, '试算请求')
        snapshot_id = data.get('snapshot_id')
        if not isinstance(snapshot_id, str):
            raise InputError('需要拓扑 ID')
        snapshot = self.topology(snapshot_id)['snapshot']
        return snapshot_id, snapshot, read_plan(data.get('plan'), snapshot)

    def rehearse(self, payload, seal=False):
        ident, snapshot, plan = self.draft(payload)
        result = simulate(snapshot, plan)
        if not seal:
            return {'snapshot_id': ident, 'plan': plan, 'result': result}
        artifact = create(ident, snapshot, plan, result)
        self.vault.write('records', artifact['id'], artifact)
        return {'id': artifact['id'], 'result_hash': artifact['result_hash']}

    def artifact(self, ident):
        return checked(self.vault.read('records', ident), ident)

    def verify(self, ident):
        return recheck(self.artifact(ident))

    def calibrate_probes(self, payload):
        data = record(payload, '探针校准请求')
        notes_payload = data.get('notes')
        if not isinstance(notes_payload, dict):
            # 兼容直接提交笔记本体的调用：顶层含 observations 时即视为笔记
            if isinstance(data.get('observations'), list):
                notes_payload = data
            else:
                raise InputError('需要 notes 探针笔记对象')
        notes = read_notebook(notes_payload)
        refine = read_refine(data.get('refine'), notes)
        snapshot = None
        plan = None
        if data.get('snapshot') is not None:
            snapshot = read_snapshot(data['snapshot'])
        if data.get('plan') is not None:
            if snapshot is None:
                raise InputError('携带检修草案时必须同时提供拓扑')
            plan = read_plan(data['plan'], snapshot)
        return analyze_probes(notes, snapshot, plan, refine)
