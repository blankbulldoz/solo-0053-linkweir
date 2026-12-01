from .domain.plan import read_plan
from .domain.revisions import compare_snapshots
from .domain.snapshot import read_snapshot
from .domain.validation import InputError, record
from .drill.analysis import analyze_group, make_artifact, verify_artifact
from .drill.request import drill_spec, read_drill_request, registered_groups
from .drill.batch import run_drill_batch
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

    # ------------------------------------------------- 物理风险组批量演练

    def _snapshot_for(self, payload):
        snapshot_id = payload.get('snapshot_id')
        if not isinstance(snapshot_id, str):
            raise InputError('需要拓扑 ID')
        return snapshot_id, self.topology(snapshot_id)['snapshot']

    def drill_groups(self, payload):
        _, snapshot = self._snapshot_for(payload)
        groups = []
        for group_id in registered_groups(snapshot):
            members = sorted(edge['id'] for edge in snapshot['spans']
                             if group_id in edge.get('risks', []))
            details = {edge['id']: edge for edge in snapshot['spans']}
            groups.append({
                'id': group_id, 'spans': members,
                'members': [{key: details[span][key] for key in
                             ('id', 'source', 'target', 'capacity', 'delay')}
                            for span in members],
            })
        return {'snapshot_id': digest(snapshot), 'groups': groups}

    def drill_group(self, payload):
        snapshot_id, snapshot = self._snapshot_for(payload)
        mode = payload.get('mode', 'solo')
        group = payload.get('group')
        if not isinstance(group, str):
            raise InputError('需要风险组 ID')
        request = read_drill_request(
            {key: payload[key] for key in ('window', 'plan', 'extra')
             if key in payload} | {'modes': [mode], 'groups': [group]}, snapshot)
        spec = drill_spec(request, request['modes'][0], request['groups'][0])
        result = analyze_group(snapshot, spec)
        artifact = make_artifact(snapshot, spec, result)
        self.vault.write('drills', artifact['id'], artifact)
        return artifact

    def drill_batch(self, payload):
        snapshot_id, snapshot = self._snapshot_for(payload)
        stored = []

        def sink(artifact):
            self.vault.write('drills', artifact['id'], artifact)
            stored.append(artifact['id'])

        report = run_drill_batch(snapshot, payload, sink=sink)
        report['snapshot_id'] = snapshot_id
        report['stored_run_ids'] = stored
        return report

    def drill_run(self, ident):
        return checked(self.vault.read('drills', ident), ident)

    def drill_verify(self, ident):
        return verify_artifact(self.drill_run(ident))
