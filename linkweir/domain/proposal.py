"""增容提案输入的解析与边界校验。

提案描述 3–8 条候选线路上的离散升级档（每档给出目标容量与费用）以及总预算。
评估始终复用同一套拓扑、原检修草案（限额）和需求排序，本模块只负责把外部
输入归一化为引擎可直接消费的结构。
"""
from .validation import InputError, code, entries, integer, record, text, unique

MIN_CANDIDATES = 3
MAX_CANDIDATES = 8
MAX_TIERS = 6
MAX_COST = 10**12
MAX_BUDGET = 10**15


def read_tier(value, candidate_id):
    row = record(value, f'候选 {candidate_id} 的升级档')
    ident = code(row.get('id'), '升级档 ID')
    capacity = integer(row.get('capacity'), f'升级档 {ident} 容量', 1, 100_000)
    cost = integer(row.get('cost'), f'升级档 {ident} 费用', 0, MAX_COST)
    label = row.get('label')
    return {
        'id': ident,
        'capacity': capacity,
        'cost': cost,
        **({'label': text(label, f'升级档 {ident} 名称')} if isinstance(label, str) and label.strip() else {}),
    }


def read_proposal(value, snapshot):
    row = record(value, '增容提案')
    spans = {edge['id']: edge for edge in snapshot['spans']}
    raw_candidates = entries(row.get('candidates'), '候选线路', MAX_CANDIDATES)
    if len(raw_candidates) < MIN_CANDIDATES:
        raise InputError(f'增容提案需要 {MIN_CANDIDATES}–{MAX_CANDIDATES} 条候选线路，当前 {len(raw_candidates)} 条')
    budget = integer(row.get('budget'), '总预算', 0, MAX_BUDGET)
    name = text(row.get('name', '增容提案'), '提案名称')
    unit = row.get('cost_unit', '成本单位')
    if unit is None:
        unit = '成本点'
    if not isinstance(unit, str) or not 1 <= len(unit.strip()) <= 12 or any(ord(c) < 32 for c in unit):
        raise InputError('成本单位必须为 1–12 个可显示字符')

    candidates = []
    seen_spans = set()
    for item in raw_candidates:
        record(item, '候选线路')
        span_id = code(item.get('span'), '候选线路 ID')
        if span_id not in spans:
            raise InputError(f'候选线路引用了不存在的线路 {span_id}')
        if span_id in seen_spans:
            raise InputError(f'候选线路 {span_id} 重复：每条线路只能给出一份升级档菜单')
        seen_spans.add(span_id)
        raw_tiers = entries(item.get('tiers'), f'线路 {span_id} 的升级档', MAX_TIERS)
        if not raw_tiers:
            raise InputError(f'候选线路 {span_id} 至少需要一个升级档')
        tiers = [read_tier(tier, span_id) for tier in raw_tiers]
        unique(tiers, f'线路 {span_id} 的升级档 ID')
        label = item.get('label')
        candidate = {
            'span': span_id,
            'base_capacity': spans[span_id]['capacity'],
            'tiers': tiers,
        }
        if isinstance(label, str) and label.strip():
            candidate['label'] = text(label, f'候选线路 {span_id} 名称')
        candidates.append(candidate)
    return {'name': name, 'budget': budget, 'cost_unit': unit.strip(), 'candidates': candidates}


def selection_levels(proposal, selection):
    """把复核请求中的 {线路 ID: 档位 ID} 解析为 {线路 ID: 目标容量} 与稀疏选择。"""
    if selection is None:
        return {}, {}
    if not isinstance(selection, dict):
        raise InputError('方案选择必须是线路到升级档的对象')
    by_span = {candidate['span']: candidate for candidate in proposal['candidates']}
    levels, resolved = {}, {}
    for span_id, tier_id in selection.items():
        candidate = by_span.get(span_id)
        if candidate is None:
            raise InputError(f'选择引用了非候选线路 {span_id}')
        if tier_id is None:
            continue
        tier = next((item for item in candidate['tiers'] if item['id'] == tier_id), None)
        if tier is None:
            raise InputError(f'线路 {span_id} 没有升级档 {tier_id}')
        levels[span_id] = tier['capacity']
        resolved[span_id] = tier['id']
    return levels, resolved
