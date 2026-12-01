from .domain.plan import read_plan
from .domain.quota import read_quota
from .domain.revisions import compare_snapshots
from .domain.reviews import append_reviews, read_reviews
from .domain.snapshot import read_snapshot
from .domain.validation import InputError, record
from .engine.derive import derive
from .engine.quota import assess, merge_ranges
from .engine.simulation import simulate
from .vault.assessments import checked_assessment, create_assessment
from .vault.canonical import digest
from .vault.folder import IntegrityError
from .vault.records import checked, create
from .vault.recheck import recheck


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

    def derive(self, payload):
        """Derive the handover and one-minute-restore plans from a draft."""
        ident, snapshot, plan = self.draft(payload)
        try:
            derived = derive(snapshot, plan)
        except ValueError as exc:
            raise InputError(str(exc)) from exc
        return {'snapshot_id': ident, 'source': plan['name'],
                'plans': {key: read_plan(value, snapshot) for key, value in derived['plans'].items()},
                'basis': derived['basis']}

    def quota(self, payload):
        """Validate and normalize a quota policy against a stored topology."""
        data = record(payload, '额度策略请求')
        snapshot_id = data.get('snapshot_id')
        if not isinstance(snapshot_id, str):
            raise InputError('需要拓扑 ID')
        snapshot = self.topology(snapshot_id)['snapshot']
        return {'snapshot_id': snapshot_id,
                'policy': read_quota(data.get('policy'), self._demands(snapshot))}

    @staticmethod
    def _demands(snapshot):
        return {row['id']: row for row in snapshot['demands']}

    def _replay(self, data, seal):
        """Resolve the replay an assessment judges.

        A sealed replay is addressed by ID, so several duty groups share one
        replay and one result hash.  A preview may also propose a draft; when
        the verdict itself is sealed, that draft's replay is sealed once so
        the evidence keeps a stable basis.
        """
        if 'replay_id' in data:
            ident = data['replay_id']
            if not isinstance(ident, str):
                raise InputError('封存预演 ID 必须是字符串')
            return self.artifact(ident)
        if not seal:
            ident, snapshot, plan = self.draft(data)
            result = simulate(snapshot, plan)
            return {'id': None, 'snapshot_id': ident, 'snapshot': snapshot, 'plan': plan,
                    'result': result, 'result_hash': digest(result)}
        sealed = self.rehearse(data, seal=True)
        return self.artifact(sealed['id'])

    def assess(self, payload, seal=True):
        """Judge one replay under a quota policy without replaying it twice."""
        data = record(payload, '额度判定')
        replay = self._replay(data, seal)
        policy = read_quota(data.get('policy'), self._demands(replay['snapshot']))
        reviews = read_reviews(data.get('reviews'), replay['plan']['window'])
        verdict = assess(replay['result'], policy, reviews)
        document = self._document(replay, policy, reviews, [], verdict)
        if not seal:
            return document
        artifact = create_assessment(replay['snapshot_id'], replay['id'], replay['result_hash'],
                                     policy, reviews, [], verdict)
        self.vault.write('assessments', artifact['id'], artifact)
        return {'id': artifact['id'], **document}

    @staticmethod
    def _document(replay, policy, reviews, prior_union, verdict):
        return {'replay_id': replay['id'], 'replay_hash': replay['result_hash'],
                'snapshot_id': replay['snapshot_id'], 'plan_name': replay['plan']['name'],
                'policy': policy, 'reviews': reviews, 'prior_union': prior_union, 'verdict': verdict}

    def assessment(self, ident):
        return checked_assessment(self.vault.read('assessments', ident), ident)

    def _recompute(self, record_):
        replay = self.artifact(record_['replay_id'])
        return replay, assess(replay['result'], record_['policy'], record_['reviews'], record_['prior_union'])

    def verify_assessment(self, ident):
        """Recompute every duty group from the same sealed replay."""
        record_ = self.assessment(ident)
        _, verdict = self._recompute(record_)
        if digest(verdict) != digest(record_['verdict']):
            raise IntegrityError('当前规约的额度判定与归档不同')
        return {'id': ident, 'ruleset': record_['ruleset'], 'replay_id': record_['replay_id'],
                'approved': verdict['approved'], 'verified': True,
                'groups': [{'id': group['id'], 'approved': group['approved'],
                            'counted': group['counted'], 'violations': group['violations']}
                           for group in verdict['groups']]}

    def verify_group(self, ident, group_id):
        """Recheck one duty group; the other group's judgement is untouched."""
        record_ = self.assessment(ident)
        stored = {group['id']: group for group in record_['verdict']['groups']}
        if group_id not in stored:
            raise InputError(f'判定中没有用户组 {group_id}')
        _, verdict = self._recompute(record_)
        current = {group['id']: group for group in verdict['groups']}
        if digest(current[group_id]) != digest(stored[group_id]):
            raise IntegrityError(f'用户组 {group_id} 的复核结果与归档不同')
        group = stored[group_id]
        return {'id': ident, 'replay_id': record_['replay_id'], 'group': group,
                'approved': group['approved'], 'verified': True}

    def append_review(self, ident, payload):
        """Add follow-up reviews to a sealed assessment.

        The sealed replay is reused as-is.  Review minutes are unioned, so a
        window already covered by earlier reviews is not counted again; the
        verdict covers the union and ``added`` lists only newly covered
        minutes.
        """
        data = record(payload, '追加复查')
        record_ = self.assessment(ident)
        replay = self.artifact(record_['replay_id'])
        extra = read_reviews(data.get('reviews'), replay['plan']['window'], default=False)
        if not extra:
            raise InputError('追加复查至少需要一个窗口')
        combined = append_reviews(record_['reviews'], extra)
        prior_union = merge_ranges([[item['window']['start'], item['window']['end']]
                                    for item in record_['reviews']])
        verdict = assess(replay['result'], record_['policy'], combined, prior_union)
        artifact = create_assessment(record_['snapshot_id'], record_['replay_id'], record_['replay_hash'],
                                     record_['policy'], combined, prior_union, verdict)
        self.vault.write('assessments', artifact['id'], artifact)
        return {'id': artifact['id'], **self._document(replay, record_['policy'], combined, prior_union, verdict)}
