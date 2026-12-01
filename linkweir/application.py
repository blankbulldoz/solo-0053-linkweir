from .domain.plan import read_plan
from .domain.proposal import read_proposal
from .domain.revisions import compare_snapshots
from .domain.snapshot import read_snapshot
from .domain.validation import InputError, record
from .engine.expansion import analyze as analyze_expansion
from .engine.expansion import verify_selection as verify_expansion_selection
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

    def expansion_analyze(self, payload):
        data = record(payload, '增容提案请求')
        snapshot = read_snapshot(data.get('snapshot'))
        plan = read_plan(data.get('plan'), snapshot)
        proposal = read_proposal(data.get('expansion'), snapshot)
        return analyze_expansion(snapshot, plan, proposal)

    def expansion_verify(self, payload):
        data = record(payload, '增容复核请求')
        snapshot = read_snapshot(data.get('snapshot'))
        plan = read_plan(data.get('plan'), snapshot)
        proposal = read_proposal(data.get('expansion'), snapshot)
        selection = data.get('selection') or {}
        reported = data.get('reported')
        return verify_expansion_selection(snapshot, plan, proposal, selection, reported)
