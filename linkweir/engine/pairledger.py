class PairLedger:
    """成对通路票的余量账本。

    已签发业务的扣量落在 ``remaining`` 上；正在评估、尚未整对确认的扣量放在
    ``tentative`` 里，对排在后面的业务不可见。一程失败时调用 release 即可回收
    两程原本准备消耗的全部余量。
    """

    def __init__(self, capacity_map):
        self.capacity = dict(capacity_map)
        self.remaining = dict(capacity_map)
        self.tentative = {}
        self.consumers = {ident: [] for ident in capacity_map}

    def available(self, span_id):
        return self.remaining[span_id] - self.tentative.get(span_id, 0)

    def reserve(self, span_id, rate):
        self.tentative[span_id] = self.tentative.get(span_id, 0) + rate

    def commit(self, ticket_id, path, rate):
        for span_id in path:
            amount = self.tentative.pop(span_id)
            self.remaining[span_id] -= amount
            self.consumers[span_id].append({'ticket': ticket_id, 'rate': rate})

    def release(self, reservations):
        """回收整对票在两程上预留但未提交的全部余量，返回逐段回收明细。"""
        released = []
        for span_id, amount in reservations:
            self.tentative[span_id] -= amount
            if self.tentative[span_id] == 0:
                del self.tentative[span_id]
            released.append({'span': span_id, 'rate': amount})
        return released

    def consume_oneway(self, ticket_id, path, rate):
        """单向票直接扣减已确认余量，并立即对后续业务可见。"""
        for span_id in path:
            self.remaining[span_id] -= rate
            self.consumers[span_id].append({'ticket': ticket_id, 'rate': rate})

    def rows(self):
        return {ident: {'cap': cap, 'used': cap - self.remaining[ident],
                        'remaining': self.remaining[ident]}
                for ident, cap in self.capacity.items()}
