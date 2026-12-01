from . import RULESET
from .domain.council import combine, deliberate
from .domain.plan import read_plan
from .domain.revisions import compare_snapshots
from .domain.snapshot import read_snapshot
from .domain.validation import InputError, record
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

    def _council_inputs(self, payload):
        data = record(payload, '合议请求')
        ids = {}
        for side in ('base', 'left', 'right'):
            if not isinstance(data.get(side), str):
                raise InputError(f'需要{side}档案 ID')
            ids[side] = data[side]
        archives = {side: self.artifact(ident) for side, ident in ids.items()}
        for archive in archives.values():
            if archive.get('ruleset') != RULESET:
                raise IntegrityError('此档案使用不同计算规约')
        if len({archive['snapshot_id'] for archive in archives.values()}) != 1:
            raise InputError('三份档案必须基于同一拓扑')
        plans = {side: archive['plan'] for side, archive in archives.items()}
        return ids, plans, archives['base']['snapshot'], archives['base']['snapshot_id']

    def council(self, payload):
        ids, plans, snapshot, snapshot_id = self._council_inputs(payload)
        return {'snapshot_id': snapshot_id, 'ids': ids, **deliberate(snapshot, plans)}

    def seal_council(self, payload):
        data = record(payload, '合议请求')
        ids, plans, snapshot, snapshot_id = self._council_inputs(data)
        choices = data.get('choices', {})
        if not isinstance(choices, dict):
            raise InputError('choices 必须为对象')
        plan, merge = combine(snapshot, plans, ids, choices)
        result = simulate(snapshot, plan)
        artifact = create(snapshot_id, snapshot, plan, result, merge)
        self.vault.write('records', artifact['id'], artifact)
        return {'id': artifact['id'], 'result_hash': artifact['result_hash']}
