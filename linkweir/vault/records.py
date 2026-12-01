from .. import RULESET
from .canonical import digest
from .folder import IntegrityError


def create(snapshot_id, snapshot, plan, result, merge=None):
    content = {'ruleset': RULESET, 'snapshot_id': snapshot_id, 'snapshot': snapshot,
               'plan': plan, 'result': result, 'result_hash': digest(result)}
    if merge is not None:
        content['merge'] = merge
    return {'id': digest(content), **content}


def checked(record, ident):
    try:
        if record['id'] != ident or digest({k: v for k, v in record.items() if k != 'id'}) != ident:
            raise IntegrityError('档案摘要与文件标识不一致')
        if digest(record['snapshot']) != record['snapshot_id'] or digest(record['result']) != record['result_hash']:
            raise IntegrityError('输入或结果摘要不匹配')
    except (TypeError, KeyError, AttributeError, ValueError, RecursionError) as exc:
        raise IntegrityError('档案结构或编码无效') from exc
    return record
