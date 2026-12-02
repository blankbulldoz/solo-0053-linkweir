from .domain.placement import read_placement
from .domain.plan import read_plan
from .domain.revisions import compare_snapshots
from .domain.snapshot import read_snapshot
from .domain.validation import InputError, record
from .engine import placement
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

    def starts(self, payload):
        ident, snapshot, plan = self.draft(payload)
        data = record(payload, '开工候选请求')
        chain = read_placement(data.get('chain'), snapshot, plan)
        try:
            result = placement.plan_starts(snapshot, plan, chain)
        except LookupError as exc:
            return {'snapshot_id': ident, 'plan': plan, 'chain': chain,
                    'result': {**skeleton(chain), 'earliest': None, 'wait_limited': None,
                               'reason': str(exc)}, 'explain': []}
        minutes = _explain_minutes(data.get('explain'), result, chain)
        explained = placement.explain(snapshot, plan, chain, minutes)
        for row in explained:
            if result['wait_limited'] is not None and row['start'] == result['wait_limited']['start']:
                row['neighbours'] = placement.neighbours(snapshot, plan, chain, row)
        return {'snapshot_id': ident, 'plan': plan, 'chain': chain,
                'result': result, 'explain': explained}

    def artifact(self, ident):
        return checked(self.vault.read('records', ident), ident)

    def verify(self, ident):
        return recheck(self.artifact(ident))


def skeleton(chain):
    return {'length': chain['length'], 'range': chain['range'], 'wait': chain['wait']}


def _explain_minutes(value, result, chain):
    low, high = chain['range']['start'], chain['range']['end']
    if value is None or value == []:
        minutes = {result['earliest']['start']}
        if result['wait_limited'] is not None:
            chosen = result['wait_limited']['start']
            minutes.update({chosen, max(low, chosen - 1), min(high, chosen + 1)})
        return sorted(minutes)
    if not isinstance(value, list) or len(value) > 12:
        raise InputError('解释分钟需要为数组，最多 12 项')
    minutes = []
    for item in value:
        if type(item) is not int or not low <= item <= high:
            raise InputError(f'解释分钟必须为 {low}–{high} 的整数')
        minutes.append(item)
    return sorted(set(minutes))
