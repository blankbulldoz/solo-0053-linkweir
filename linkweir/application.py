from .domain.plan import read_plan
from .domain.revisions import compare_snapshots
from .domain.snapshot import read_snapshot
from .domain.validation import InputError, record
from .engine.simulation import simulate
from .engine.withdraw import evaluate_set, withdraw_trial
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

    def withdraw_trial(self, payload):
        snapshot_id, snapshot, plan = self.draft(payload)
        segment_start, target_id, allowed = self._withdraw_request(payload)
        try:
            trial = withdraw_trial(snapshot, plan, segment_start, target_id, allowed)
        except ValueError as exc:
            raise InputError(str(exc)) from exc
        return {'snapshot_id': snapshot_id, 'plan': plan, 'trial': trial}

    def withdraw_evaluate(self, payload):
        snapshot_id, snapshot, plan = self.draft(payload)
        segment_start, target_id, orders = self._withdraw_request(payload, orders_required=True)
        try:
            evaluation = evaluate_set(snapshot, plan, segment_start, target_id, orders)
        except ValueError as exc:
            raise InputError(str(exc)) from exc
        return {'snapshot_id': snapshot_id, 'plan': plan, 'evaluation': evaluation}

    @staticmethod
    def _withdraw_request(payload, orders_required=False):
        data = record(payload, '撤单试算请求')
        segment_start = data.get('segment_start')
        if type(segment_start) is not int:
            raise InputError('需要整数时间段起点 segment_start')
        target_id = data.get('demand_id')
        if not isinstance(target_id, str) or not target_id:
            raise InputError('需要需求 ID demand_id')
        raw_orders = data.get('orders', data.get('order_ids'))
        if raw_orders is None:
            if orders_required:
                raise InputError('需要撤回作业 ID 数组 orders')
            return segment_start, target_id, None
        if not isinstance(raw_orders, list) or not all(isinstance(item, str) for item in raw_orders):
            raise InputError('orders/order_ids 必须为作业 ID 字符串数组')
        return segment_start, target_id, list(raw_orders)
