from .. import ASSESS_RULESET
from .canonical import digest
from .folder import IntegrityError


def create_assessment(snapshot_id, record_id, result_hash, policy, reviews, prior_union, verdict):
    content = {'ruleset': ASSESS_RULESET, 'snapshot_id': snapshot_id,
               'replay_id': record_id, 'replay_hash': result_hash,
               'policy': policy, 'reviews': reviews, 'prior_union': prior_union,
               'verdict': verdict}
    return {'id': digest(content), **content}


def checked_assessment(record, ident):
    try:
        if record['id'] != ident or digest({k: v for k, v in record.items() if k != 'id'}) != ident:
            raise IntegrityError('额度判定档案摘要与文件标识不一致')
        if record['ruleset'] != ASSESS_RULESET:
            raise IntegrityError('此额度判定使用不同计算规约')
    except (TypeError, KeyError, AttributeError, ValueError, RecursionError) as exc:
        raise IntegrityError('额度判定档案结构或编码无效') from exc
    return record
