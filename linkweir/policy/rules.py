"""穿越规则求值：把少量规则展开到每条线路 × 每个业务类别。

规则只在 (区界, 方向) 上声明一次，类别组让同一条规则复用到多个类别。
每次判定都返回命中的规则 ID 或缺省效力，保证结论可以追溯到单条线路上的
单次穿越。
"""


class PolicyBook:
    def __init__(self, snapshot):
        self.default = snapshot['default']
        self.classes = snapshot['classes']
        # 类别 -> 直接所属的组
        self.groups_of = {klass: [] for klass in snapshot['classes']}
        for group in snapshot['groups']:
            for member in group['members']:
                self.groups_of[member].append(group['id'])
        # (selector_kind, selector_name, boundary, direction) -> 按输入顺序排列的规则
        self._exact = {}
        for rule in snapshot['rules']:
            key = (rule['selector'], rule['name'], rule['boundary'], rule['direction'])
            self._exact.setdefault(key, []).append(rule)

    def _candidates(self, klass, boundary, direction):
        """先类别专用规则，后类别组规则；同层保持声明顺序。"""
        matched = list(self._exact.get(('class', klass, boundary, direction), ()))
        for group in self.groups_of.get(klass, ()):
            matched.extend(self._exact.get(('group', group, boundary, direction), ()))
        return matched

    def evaluate(self, klass, crossing):
        """返回 (是否放行, 证据)。区内线路没有 crossing，直接放行。"""
        if crossing is None:
            return True, {'kind': 'internal'}
        boundary = crossing['boundary']
        direction = crossing['direction']
        rules = self._candidates(klass, boundary, direction)
        if rules:
            rule = rules[-1]  # 显式规则以最后声明者为准，同时保留完整命中链
            return rule['effect'] == 'allow', {
                'kind': 'rule', 'boundary': boundary, 'direction': direction,
                'effect': rule['effect'], 'rule_id': rule['id'],
                'matched_rule_ids': [item['id'] for item in rules],
            }
        return self.default == 'allow', {
            'kind': 'default', 'boundary': boundary, 'direction': direction,
            'effect': self.default,
        }

    def link_allowed(self, klass, link):
        return self.evaluate(klass, link['crossing'])
