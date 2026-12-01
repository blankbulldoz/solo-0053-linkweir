import json
from pathlib import Path

from .domain.crew import read_crew_scenario, starts_from_schedule
from .domain.plan import read_plan
from .domain.revisions import compare_snapshots
from .domain.snapshot import read_snapshot
from .domain.validation import InputError, record
from .engine.crew import verify_schedule
from .engine.simulation import simulate
from .vault.canonical import digest
from .vault.crew_records import build_comparison, checked_crew, create_crew_artifact, recheck_crew
from .vault.folder import IntegrityError
from .vault.recheck import recheck
from .vault.records import checked, create

CREW_EXAMPLE = Path(__file__).resolve().parents[1] / 'examples' / 'crew-schedule.json'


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

    # -- 检修班组排程页 -------------------------------------------------

    def crew_scenario(self):
        raw = json.loads(CREW_EXAMPLE.read_bytes())
        return {'scenario': read_crew_scenario(raw)}

    def crew_solve(self, payload):
        scenario, run = build_comparison(payload)
        if run['kind'] == 'compare':
            return {'strategy': 'compare', 'scenario': scenario,
                    'comparison': run['comparison']}
        return {'strategy': run['strategy'], 'scenario': scenario,
                'result': run['result']}

    def crew_verify(self, payload):
        if not isinstance(payload, dict):
            raise InputError('核验请求必须是对象')
        scenario = read_crew_scenario(payload.get('scenario'))
        starts = starts_from_schedule(payload.get('schedule') or {})
        known = {job['id'] for job in scenario['jobs']}
        unknown = set(starts) - known
        if unknown:
            raise InputError(f'排法引用了场景中不存在的作业：{"、".join(sorted(unknown))}')
        missing = known - set(starts)
        if missing:
            raise InputError(f'排法缺少作业开工时刻：{"、".join(sorted(missing))}')
        return {'verification': verify_schedule(scenario, starts)}

    def seal_crew(self, payload):
        artifact = create_crew_artifact(payload)
        self.vault.write('crew', artifact['id'], artifact)
        return {'id': artifact['id'], 'evidence_hash': artifact['evidence_hash']}

    def crew_artifact(self, ident):
        return checked_crew(self.vault.read('crew', ident), ident)

    def crew_verify_archive(self, ident):
        return recheck_crew(self.crew_artifact(ident))
