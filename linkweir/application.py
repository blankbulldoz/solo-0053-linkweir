from .domain.campaign import read_campaign
from .domain.plan import read_plan
from .domain.revisions import compare_snapshots
from .domain.snapshot import read_snapshot
from .domain.validation import InputError, record
from .engine import schedule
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

    def _campaign(self, payload):
        data = record(payload, '排程请求')
        snapshot_id = data.get('snapshot_id')
        if not isinstance(snapshot_id, str):
            raise InputError('需要拓扑 ID')
        if len(snapshot_id) != 64:
            raise InputError('拓扑 ID 必须是 64 位摘要')
        snapshot = self.topology(snapshot_id)['snapshot']
        campaign = read_campaign(data.get('campaign'), snapshot)
        locked = data.get('locked') or {}
        if not isinstance(locked, dict):
            raise InputError('锁定起点必须是对象')
        open_jobs = data.get('open_jobs')
        if open_jobs is not None and not isinstance(open_jobs, list):
            raise InputError('可调作业必须是数组')
        return snapshot_id, campaign, locked, open_jobs

    def schedule(self, payload):
        """Allocate every job start against the cycle quotas."""
        snapshot_id, campaign, locked, open_jobs = self._campaign(payload)
        truth = schedule.naive_earliest(campaign)
        plan = schedule.solve(campaign, locked, open_jobs)
        if plan['status'] != 'planned':
            return {'snapshot_id': snapshot_id, 'campaign': campaign, 'planned': False,
                    'reason': plan['status'], 'naive': truth,
                    'diagnosis': schedule.diagnose(campaign, locked, open_jobs)}
        return {'snapshot_id': snapshot_id, 'campaign': campaign, 'planned': True,
                'evidence': schedule.report(campaign, plan['starts'], truth),
                'nodes': plan['nodes']}

    def adjust(self, payload):
        """Re-plan the movable jobs while locked starts stay fixed.

        Unless ``open_jobs`` names a subset, every unlocked job is re-planned;
        locked starts never move, so the adjusted evidence still describes a
        complete feasible plan for both teams.
        """
        snapshot_id, campaign, locked, open_jobs = self._campaign(payload)
        known = {job['id'] for job in campaign['jobs']}
        unknown = (set(locked) | set(open_jobs or [])) - known
        if unknown:
            raise InputError(f"排程请求引用了不存在的作业：{'、'.join(sorted(unknown))}")
        plan = schedule.solve(campaign, locked, open_jobs)
        if plan['status'] != 'planned':
            return {'snapshot_id': snapshot_id, 'planned': False, 'reason': plan['status'],
                    'locked': locked,
                    'diagnosis': schedule.diagnose(campaign, locked, open_jobs)}
        moved = set(plan['starts']) - set(locked)
        return {'snapshot_id': snapshot_id, 'planned': True, 'locked': locked,
                'moved': sorted(moved),
                'evidence': schedule.report(campaign, plan['starts'],
                                            schedule.naive_earliest(campaign))}

    def cycle_audit(self, payload):
        """One team checks its own cycles against a kept plan."""
        snapshot_id, campaign, _, _ = self._campaign(payload)
        starts = payload.get('starts')
        if not isinstance(starts, dict) or any(
                not isinstance(k, str) or type(v) is not int for k, v in starts.items()):
            raise InputError('排程起点必须是作业到整数的对象')
        team = payload.get('team')
        if not isinstance(team, str):
            raise InputError('需要班组名称')
        group = next((row for row in schedule.teams(campaign, starts) if row['team'] == team), None)
        if group is None:
            raise InputError(f'排程中没有班组 {team} 的周期')
        problems = [row for row in schedule.violations(campaign, starts)
                    if row.get('team') == team or team in row.get('team', '')]
        cells = [row for row in schedule.consumption(campaign, starts)['cycles']
                 if row['team'] == team]
        return {'snapshot_id': snapshot_id, 'team': team, 'cycles': cells, 'totals': group,
                'violations': problems, 'ok': not problems}
