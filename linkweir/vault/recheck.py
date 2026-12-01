from .. import RULESET
from ..domain.plan import read_plan
from ..domain.snapshot import read_snapshot
from ..domain.validation import InputError
from ..engine.simulation import simulate
from .canonical import digest
from .folder import IntegrityError


def recheck(record):
    if record.get('ruleset') != RULESET:
        raise IntegrityError('此档案使用不同计算规约')
    try:
        # 规范化档案内的原始输入；两份独立读取结果必须完全一致，
        # 防止档案被加入无法通过规约的多余字段。
        snapshot = read_snapshot(record.get('snapshot'))
        plan = read_plan(record.get('plan'), snapshot)
        twin_snapshot = read_snapshot(record.get('snapshot'))
        twin_plan = read_plan(record.get('plan'), twin_snapshot)
    except InputError as exc:
        raise IntegrityError('档案输入不符合规约') from exc
    if snapshot != twin_snapshot or plan != twin_plan:
        raise IntegrityError('档案输入未规范化')
    result = simulate(snapshot, plan)
    if digest(result) != record['result_hash']:
        raise IntegrityError('当前规约的计算结果与归档不同')
    return {'id': record['id'], 'ruleset': RULESET, 'result_hash': record['result_hash'], 'verified': True}
