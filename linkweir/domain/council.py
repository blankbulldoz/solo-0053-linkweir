"""两班档案与共同祖先的三方合议。

两个分站从同一份草案各自封存后才碰头。合议先交付逐项冲突与提议，
值班员逐条处置后才重放并保存新提案。即使字段都可合并，只要合并后
出现两班封存都未覆盖的承载组合，也必须在确认前可见。
"""
from .interval import active
from .plan import read_plan
from .validation import InputError

ORDER_FIELDS = ('name', 'span', 'cap', 'start', 'end')
SIDES = ('base', 'left', 'right')


def review_load(window, spans, merged, left, right):
    """找出合并方案中两班封存都未覆盖的线路承载组合。

    合并方案在某分钟某线路上的生效作业集合若与甲班、乙班各自都不相同，
    则该承载状态没有任何一班的重放证据，确认前必须可见。同线路上叠加
    作业取最小限额，与重放口径一致。
    """
    low, high = window['start'], window['end']
    sides = {'merged': merged, 'left': left, 'right': right}
    touched = sorted({order['span'] for orders in sides.values() for order in orders})
    review = []
    for span in touched:
        natural = spans[span]['capacity']
        bounds = {low, high}
        for orders in sides.values():
            for order in orders:
                if order['span'] == span:
                    bounds.add(min(high, max(low, order['start'])))
                    bounds.add(min(high, max(low, order['end'])))
        points = sorted(bounds)
        for begin, end in zip(points, points[1:]):
            regimes = {}
            for name, orders in sides.items():
                current = [order for order in orders if order['span'] == span and active(order, begin)]
                regimes[name] = (tuple(sorted(order['id'] for order in current)),
                                 min((order['cap'] for order in current), default=natural))
            if regimes['merged'][0] in (regimes['left'][0], regimes['right'][0]):
                continue
            entry = {'span': span, 'start': begin, 'end': end,
                     'active': {name: list(ids) for name, (ids, _) in regimes.items()},
                     'caps': {name: cap for name, (_, cap) in regimes.items()}}
            if review and _extends(review[-1], entry):
                review[-1]['end'] = end
            else:
                review.append(entry)
    for entry in review:
        entry['reason'] = _reason(entry)
    return review


def _extends(last, entry):
    return (last['span'] == entry['span'] and last['end'] == entry['start']
            and last['active'] == entry['active'] and last['caps'] == entry['caps'])


def _reason(entry):
    def text(ids):
        return '、'.join(ids) if ids else '无作业'

    caps, current = entry['caps'], entry['active']
    return (f"线路 {entry['span']} [{entry['start']}, {entry['end']})：合并后生效 "
            f"{text(current['merged'])}（限额 {caps['merged']} Mbps），甲班为 "
            f"{text(current['left'])}（{caps['left']} Mbps）、乙班为 {text(current['right'])}"
            f"（{caps['right']} Mbps）；两班封存均未覆盖该组合，需复核承载")


def _scalar(item):
    base, left, right = (item[side] for side in SIDES)
    if left == right:
        item.update(state='same', proposal=left)
        item['origins'] = {'value': 'base' if left == base else 'both'}
    elif base == left:
        item.update(state='auto', source='right', proposal=right)
        item['origins'] = {'value': 'right'}
    elif base == right:
        item.update(state='auto', source='left', proposal=left)
        item['origins'] = {'value': 'left'}
    else:
        item.update(state='conflict', detail='value', proposal=None)
    return item


def _origin(base, value, side):
    if base is not None and value == base:
        return 'base'
    return side or 'both'


def _order(item):
    base, left, right = (item[side] for side in SIDES)
    if left == right or base == left or base == right:
        if left == right:
            state, source, proposal = 'same', None, left
        elif base == left:
            state, source, proposal = 'auto', 'right', right
        else:
            state, source, proposal = 'auto', 'left', left
        item.update(state=state, proposal=proposal)
        if source:
            item['source'] = source
        if proposal is not None:
            item['origins'] = {field: _origin(base and base[field], proposal[field], source)
                               for field in ORDER_FIELDS}
        return item
    if base is None:
        item.update(state='conflict', detail='add-add', proposal=None)
    elif left is None:
        item.update(state='conflict', detail='delete-edit', proposal=None)
    elif right is None:
        item.update(state='conflict', detail='edit-delete', proposal=None)
    else:
        merged, origins, conflicted, cells = {}, {}, [], {}
        for field in ORDER_FIELDS:
            ancestor, own, other = base[field], left[field], right[field]
            cells[field] = {'base': ancestor, 'left': own, 'right': other}
            if own == other:
                merged[field] = own
                origins[field] = 'base' if own == ancestor else 'both'
            elif ancestor == own:
                merged[field] = other
                origins[field] = 'right'
            elif ancestor == other:
                merged[field] = own
                origins[field] = 'left'
            else:
                conflicted.append(field)
        item['fields'] = cells
        if conflicted:
            item.update(state='conflict', detail='fields', proposal=None)
            item['conflicted'] = conflicted
        else:
            item.update(state='merged', proposal={'id': item['id'], **merged})
            item['origins'] = origins
    return item


def _items(plans):
    def item(key, kind, value_of):
        return {'key': key, 'kind': kind, **{side: value_of(side) for side in SIDES}}

    items = [_scalar(item('plan:name', 'name', lambda side: plans[side]['name'])),
             _scalar(item('plan:window', 'window', lambda side: plans[side]['window']))]
    orders = {side: {order['id']: order for order in plans[side]['orders']} for side in SIDES}
    for ident in sorted(set().union(*(set(side) for side in orders.values()))):
        row = item(f'order:{ident}', 'order', lambda side, i=ident: orders[side].get(i))
        row['id'] = ident
        items.append(_order(row))
    bindings = {side: {row['demand']: row for row in plans[side]['bindings']} for side in SIDES}
    for demand in sorted(set().union(*(set(side) for side in bindings.values()))):
        items.append(_scalar(item(f'binding:{demand}', 'binding',
                                  lambda side, d=demand: bindings[side].get(d))))
    return items, orders


def _assemble(items, choices):
    raw = {'name': None, 'window': None, 'orders': [], 'bindings': []}
    final = {}
    for item in items:
        choice = choices.get(item['key'])
        value = item[choice] if choice else item['proposal']
        final[item['key']] = value
        if item['kind'] == 'name':
            raw['name'] = value if value is not None else item['base']
        elif item['kind'] == 'window':
            raw['window'] = value if value is not None else item['base']
        elif value is not None:
            raw['orders' if item['kind'] == 'order' else 'bindings'].append(value)
    return raw, final


def _impacts(spans, window, resolved, left, right, item):
    """冲突项的每个候选版本各自会带来哪些两班都未覆盖的承载组合。"""
    impacts = {}
    for side in SIDES:
        candidate = item[side]
        if candidate is None:
            continue
        entries = review_load(window, spans, resolved + [candidate], left, right)
        hits = [entry for entry in entries if candidate['id'] in entry['active']['merged']]
        if hits:
            impacts[side] = hits
    return impacts


def deliberate(snapshot, plans):
    """逐项冲突与提议：不写入、不重放，只交付合议内容。"""
    items, _ = _items(plans)
    spans = {edge['id']: edge for edge in snapshot['spans']}
    raw, _ = _assemble(items, {})
    resolved = raw['orders']
    window = raw['window']
    left, right = plans['left']['orders'], plans['right']['orders']
    review = review_load(window, spans, resolved, left, right)
    impacts = {item['key']: _impacts(spans, window, resolved, left, right, item)
               for item in items if item['kind'] == 'order' and item['state'] == 'conflict'}
    try:
        read_plan(raw, snapshot)
        problems = []
    except InputError as exc:
        problems = [f'按当前提议合并后草案无法通过校验：{exc}']
    return {'items': items, 'review': review, 'impacts': impacts, 'problems': problems}


def _chosen_origins(base, value, side):
    return {field: _origin(base and base[field], value[field], side) for field in ORDER_FIELDS}


def combine(snapshot, plans, ids, choices):
    """值班员处置完成后：组装合并草案并给出可入档的来源说明。"""
    items, _ = _items(plans)
    by_key = {item['key']: item for item in items}
    for key, side in choices.items():
        if key not in by_key:
            raise InputError(f'未知合议项：{key}')
        if side not in SIDES:
            raise InputError(f'合议项 {key} 的处置必须为 base、left 或 right')
    pending = [item['key'] for item in items if item['state'] == 'conflict' and item['key'] not in choices]
    if pending:
        raise InputError('冲突项未逐项处置：' + '、'.join(pending))
    raw, final = _assemble(items, choices)
    plan = read_plan(raw, snapshot)
    provenance = []
    for item in items:
        choice = choices.get(item['key'])
        entry = {'key': item['key'], 'kind': item['kind'], 'state': item['state']}
        if choice:
            entry['choice'] = choice
        value = final[item['key']]
        if item['kind'] == 'order':
            if value is None:
                entry['removed'] = True
                entry['source'] = choice or item.get('source') or 'both'
            else:
                entry['fields'] = (_chosen_origins(item['base'], value, choice) if choice
                                   else dict(item['origins']))
        else:
            entry['source'] = 'base' if value == item['base'] else (choice or item['origins']['value'])
        provenance.append(entry)
    spans = {edge['id']: edge for edge in snapshot['spans']}
    merge = {**ids, 'names': {side: plans[side]['name'] for side in SIDES},
             'items': provenance,
             'review': review_load(plan['window'], spans, plan['orders'],
                                   plans['left']['orders'], plans['right']['orders'])}
    return plan, merge
