"""物理风险组批量演练（Linkweir 扩展入口）。

公开 API：

- :func:`read_drill_request` 校验批量请求；
- :func:`run_drill_batch` 执行整批（共享对照、可取消、逐项发布）；
- :func:`analyze_group` / :func:`make_artifact` / :func:`verify_artifact`
  处理单个组 × 模式的独立证据；
- :class:`CancelToken` 支持整批停止或取消单个组；
- :func:`build_scale_snapshot` 生成 40+ 大多不相交风险组夹具。

命令行：``python3 -m linkweir.drill strait|scale|all|run|verify``。
"""

from .analysis import analyze_group, make_artifact, verify_artifact
from .batch import run_drill_batch
from .cancel import BatchCancelled, CancelToken, GroupCancelled, DrillCancelled
from .fixture import build_scale_snapshot
from .request import (ARTIFACT_KIND, BATCH_KIND, MODE_LABELS, MODES, RESULT_KIND,
                     drill_spec, read_drill_request, registered_groups)

__all__ = [
    'analyze_group', 'make_artifact', 'verify_artifact', 'run_drill_batch',
    'CancelToken', 'BatchCancelled', 'GroupCancelled', 'DrillCancelled',
    'build_scale_snapshot', 'read_drill_request', 'drill_spec',
    'registered_groups', 'MODE_LABELS', 'MODES', 'ARTIFACT_KIND',
    'RESULT_KIND', 'BATCH_KIND',
]
