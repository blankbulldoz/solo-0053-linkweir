"""堰径 · 夜班后台传输编排（nightshift）。

把夜班后台传输总量变成可复算的分钟级计划：

* ``read_nightshift`` 校验整份输入（拓扑、在线业务草案、传输任务）；
* ``plan_night_shift`` 产出满档少段与低速铺开两类排法、两个目标下的
  最优推荐、被规则否决的直觉方案以及逐段/逐线路核算明细；
* ``render_report`` 输出值班交接用的中文文本摘要。

纯标准库，计算全部为整数分钟核算，可被 HTTP 入口、CLI 与测试直接调用。
"""
import json
from pathlib import Path

from .planner import (
    EARLY,
    RECONNECT,
    NIGHT_RULESET,
    plan_document,
)
from .schema import OBJECTIVES, read_nightshift

__all__ = [
    'OBJECTIVES',
    'EARLY',
    'RECONNECT',
    'NIGHT_RULESET',
    'read_nightshift',
    'plan_night_shift',
    'plan_document',
    'load_nightshift',
    'render_report',
]


def plan_night_shift(payload):
    """校验输入并返回完整编排报告（HTTP/测试/CLI 的统一入口）。"""
    document = read_nightshift(payload)
    return plan_document(document)


def load_nightshift(path):
    """从 JSON 文件读取并校验夜班编排输入。"""
    return json.loads(Path(path).read_bytes())


def render_report(report, objective=EARLY):
    """把报告渲染为适合终端与交接说明的中文文本。"""
    from .render import render_report_text
    return render_report_text(report, objective)
