"""协作式取消令牌。

批量演练在每个风险组开始前、以及组内每个时间切片开始前检查令牌：

- ``cancel()`` 请求整批停止：在途组在当前切片边界抛出 :class:`BatchCancelled`，
  已经完整发布的组结果不受影响。
- ``cancel_group(group_id)`` 只取消指定的一个组：在途组抛出
  :class:`GroupCancelled`，批量调度隔离该组并继续其余组，
  因而可以演示“中途取消一组时仍可安全交付什么”。
"""

from threading import Event


class DrillCancelled(RuntimeError):
    """演练被取消的基类；不产生该组的半成品证据。"""


class BatchCancelled(DrillCancelled):
    def __init__(self, message='批量演练已被取消', group=None):
        super().__init__(message)
        self.group = group


class GroupCancelled(DrillCancelled):
    def __init__(self, group):
        super().__init__(f'风险组 {group} 的演练被中途取消')
        self.group = group


class CancelToken:
    def __init__(self):
        self._global = Event()
        self._groups = set()

    def cancel(self):
        """请求整批在当前边界停止。"""
        self._global.set()

    def cancel_group(self, group_id):
        """仅请求取消一个指定组（该组在切片边界中止）。"""
        self._groups.add(group_id)

    @property
    def global_cancelled(self):
        return self._global.is_set()

    def check(self, group_id=None):
        if self._global.is_set():
            raise BatchCancelled(group=group_id)
        if group_id is not None and group_id in self._groups:
            raise GroupCancelled(group_id)

    def cancelled_groups(self):
        return sorted(self._groups)
