"""班组排程证据档案：内容寻址封存与独立复算。

档案包含规范化场景、两种粒度的完整比对结果、规则版本与两级摘要；
读回时校验文件标识，``recheck_crew`` 用归档内场景按当前规约重算比对，
摘要不一致即抛 IntegrityError（HTTP 409）。
"""
from .. import CREW_RULESET
from ..domain.crew import read_crew_scenario
from ..domain.validation import InputError
from ..engine.crew import compare_strategies, solve_crew
from .canonical import digest
from .folder import IntegrityError


def build_comparison(payload):
    """从请求体解析场景并执行比对；支持 {scenario, strategy} 或裸场景。"""
    if isinstance(payload, dict) and isinstance(payload.get('scenario'), dict):
        scenario_payload = payload['scenario']
        strategy = payload.get('strategy', 'compare')
    else:
        scenario_payload = payload
        strategy = payload.get('strategy', 'compare') if isinstance(payload, dict) else 'compare'
    scenario = read_crew_scenario(scenario_payload)
    if strategy == 'compare':
        return scenario, {'kind': 'compare', 'comparison': compare_strategies(scenario)}
    if strategy in ('minute', 'boundary'):
        return scenario, {'kind': 'single', 'strategy': strategy,
                          'result': solve_crew(scenario, strategy)}
    raise InputError(f'未知排程策略：{strategy}（支持 compare、minute、boundary）')


def create_crew_artifact(payload):
    scenario, run = build_comparison(payload)
    if run['kind'] == 'compare':
        comparison = run['comparison']
        evidence_hash = digest(comparison)
        run_payload = comparison
    else:
        result = run['result']
        evidence_hash = digest(result)
        run_payload = result
    content = {
        'kind': 'crew-schedule-evidence',
        'ruleset': CREW_RULESET,
        'scenario': scenario,
        'run_kind': run['kind'],
        'run': run_payload,
        'scenario_hash': digest(scenario),
        'evidence_hash': evidence_hash,
    }
    return {'id': digest(content), **content}


def checked_crew(record, ident):
    try:
        if record['id'] != ident or digest({k: v for k, v in record.items() if k != 'id'}) != ident:
            raise IntegrityError('班组档案摘要与文件标识不一致')
        if digest(record['scenario']) != record['scenario_hash']:
            raise IntegrityError('班组场景摘要不匹配')
        if record.get('run_kind') == 'compare':
            if digest(record['run']) != record['evidence_hash']:
                raise IntegrityError('排程比对结果摘要不匹配')
        elif digest(record['run']) != record['evidence_hash']:
            raise IntegrityError('排程结果摘要不匹配')
    except (TypeError, KeyError, AttributeError, ValueError, RecursionError) as exc:
        raise IntegrityError('班组档案结构或编码无效') from exc
    return record


def recheck_crew(record):
    if record.get('ruleset') != CREW_RULESET:
        raise IntegrityError('此班组档案使用不同计算规约')
    try:
        scenario = read_crew_scenario(record.get('scenario'))
    except Exception as exc:  # InputError 等
        raise IntegrityError('班组档案输入不符合规约') from exc
    if scenario != record['scenario']:
        raise IntegrityError('班组档案场景未规范化')
    if record.get('run_kind') == 'compare':
        recomputed = compare_strategies(scenario)
        if digest(recomputed) != record['evidence_hash']:
            raise IntegrityError('当前规约的班组比对结果与归档不同')
    else:
        strategy = record['run'].get('strategy')
        if strategy not in ('minute', 'boundary'):
            raise IntegrityError('班组档案缺少有效求解策略')
        recomputed = solve_crew(scenario, strategy)
        if digest(recomputed) != record['evidence_hash']:
            raise IntegrityError('当前规约的班组排程结果与归档不同')
    return {'id': record['id'], 'ruleset': CREW_RULESET,
            'evidence_hash': record['evidence_hash'], 'verified': True}
