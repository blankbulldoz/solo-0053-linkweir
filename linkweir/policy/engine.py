"""互通策略预演引擎。

同一份网络跑两遍：
- baseline：不施加区界规约，只受容量与时延约束；
- policy：每条候选路线逐跳套用穿越规则，再参与容量竞争。

两遍都按业务类别优先级逐项签发，因此可以把「被规则卡住的候选路线」与
「规则触发改道后被挤占的余量」分别举出证据，并把每条最终路线上的每次
区界穿越追溯到具体规则。
"""
from .paths import PolicyGraph
from .rules import PolicyBook
from .. import POLICY_RULESET
from ..domain.demand import TIERS

MAX_CANDIDATES = 8
CANDIDATE_PATHS = 64


def _class_rank(klass):
    if klass in TIERS:
        return TIERS.index(klass)
    # 新增类别保持稳定的字典序，排在既有等级之后。
    return len(TIERS) + sum(ord(ch) for ch in klass)


class _Ledger:
    """一遍签发中的容量账与逐线路占用者。"""

    def __init__(self, graph):
        self.remaining = {ident: link['capacity'] for ident, link in graph.links.items()}
        self.consumers = {ident: [] for ident in graph.links}

    def can_carry(self, path, rate):
        return [ident for ident in path if self.remaining[ident] < rate]

    def admit(self, path, rate, demand_id):
        for ident in path:
            self.remaining[ident] -= rate
            self.consumers[ident].append({'demand': demand_id, 'rate': rate})

    def headroom(self, path):
        return min(self.remaining[ident] for ident in path)


def _crossing_view(link):
    crossing = link['crossing']
    if crossing is None:
        return None
    return {'link': link['id'], **crossing}


def _trace(graph, book, klass, path):
    """最终路线上的逐跳穿越判定，支持追溯到单条路线。"""
    trace = []
    for ident in path:
        link = graph.links[ident]
        if link['crossing'] is None:
            trace.append({'link': ident, 'decision': 'internal'})
            continue
        allowed, evidence = book.evaluate(klass, link['crossing'])
        trace.append({'link': ident, 'boundary': evidence['boundary'],
                      'direction': evidence['direction'],
                      'from_zone': link['crossing']['from_zone'],
                      'to_zone': link['crossing']['to_zone'],
                      'allowed': allowed, 'basis': evidence})
    return trace


def _issue(graph, book, ledger, demand, enforce_policy):
    rate = demand['rate']
    paths = graph.simple_paths(demand['source'], demand['target'], CANDIDATE_PATHS)
    basis = {'id': demand['id'], 'name': demand['name'], 'class': demand['class'], 'rate': rate}
    if not paths:
        return {**basis, 'status': 'blocked', 'reason': 'unreachable', 'path': [],
                'delay': None, 'headroom': None, 'candidates': []}

    candidates = []
    for delay, path in paths[:MAX_CANDIDATES]:
        entry = {'path': list(path), 'delay': delay}
        if enforce_policy:
            denials = []
            for ident in path:
                link = graph.links[ident]
                allowed, evidence = book.evaluate(demand['class'], link['crossing'])
                if not allowed:
                    crossing = link['crossing']
                    denials.append({'link': ident, **evidence,
                                    'from_zone': crossing['from_zone'],
                                    'to_zone': crossing['to_zone']})
            if denials:
                entry['state'] = 'policy_denied'
                entry['denials'] = denials
                candidates.append(entry)
                continue
        if delay > demand['limit']:
            entry['state'] = 'latency'
            candidates.append(entry)
            continue
        limiters = [{'link': ident, 'remaining': ledger.remaining[ident], 'need': rate}
                    for ident in ledger.can_carry(path, rate)]
        if limiters:
            entry['state'] = 'capacity'
            entry['limiters'] = limiters
            candidates.append(entry)
            continue
        ledger.admit(path, rate, demand['id'])
        ticket = {**basis, 'status': 'routed', 'reason': None, 'path': list(path),
                  'delay': delay, 'headroom': ledger.headroom(path), 'candidates': candidates}
        if enforce_policy:
            ticket['crossing_trace'] = _trace(graph, book, demand['class'], path)
        else:
            ticket['crossing_trace'] = [view for ident in path
                                        if (view := _crossing_view(graph.links[ident])) is not None]
        return ticket

    if any(candidate.get('state') == 'policy_denied' for candidate in candidates):
        reason = 'policy_blocked'
    elif any(candidate.get('state') == 'capacity' for candidate in candidates):
        reason = 'capacity'
    else:
        reason = 'latency'
    return {**basis, 'status': 'blocked', 'reason': reason, 'path': [],
            'delay': None, 'headroom': None, 'candidates': candidates}


def _link_rows(graph, baseline, policy):
    rows = []
    for ident, link in graph.links.items():
        rows.append({
            'id': ident, 'source': link['source'], 'target': link['target'],
            'capacity': link['capacity'], 'crossing': link['crossing'],
            'baseline': {'used': link['capacity'] - baseline.remaining[ident],
                         'remaining': baseline.remaining[ident],
                         'consumers': baseline.consumers[ident]},
            'policy': {'used': link['capacity'] - policy.remaining[ident],
                       'remaining': policy.remaining[ident],
                       'consumers': policy.consumers[ident]},
        })
    return sorted(rows, key=lambda row: row['id'])


def _evidence(snapshot, graph, tickets, links):
    rule_denials, detours, squeezes, reverse_allowed = [], [], [], []

    for ticket in tickets:
        pol = ticket['policy']
        base = ticket['baseline']
        for candidate in pol['candidates']:
            for denial in candidate.get('denials', ()):
                rule_denials.append({
                    'demand': ticket['id'], 'class': ticket['class'],
                    'candidate_path': candidate['path'], **denial,
                })
        if base['status'] == 'routed' and pol['status'] == 'routed' and base['path'] != pol['path']:
            blocked_here = next((candidate for candidate in pol['candidates']
                                 if candidate['path'] == base['path'] and candidate.get('state') == 'policy_denied'), None)
            detours.append({
                'demand': ticket['id'], 'class': ticket['class'],
                'baseline_path': base['path'], 'policy_path': pol['path'],
                'baseline_delay': base['delay'], 'policy_delay': pol['delay'],
                'trigger': blocked_here['denials'] if blocked_here else [],
            })

    for row in links:
        baseline_ids = {item['demand'] for item in row['baseline']['consumers']}
        policy_ids = {item['demand'] for item in row['policy']['consumers']}
        new_consumers = [item for item in row['policy']['consumers']
                         if item['demand'] not in baseline_ids]
        displaced = sorted(baseline_ids - policy_ids)
        if not new_consumers:
            continue
        # 改道后被挤掉的需求：在该线路的策略候选中因容量不足被拒。
        squeezed = []
        for ticket in tickets:
            pol = ticket['policy']
            if pol['status'] != 'blocked' or pol['reason'] != 'capacity':
                continue
            for candidate in pol['candidates']:
                if candidate.get('state') == 'capacity' and any(
                        limiter['link'] == row['id'] for limiter in candidate.get('limiters', ())):
                    squeezed.append({'demand': ticket['id'], 'class': ticket['class'],
                                     'candidate_path': candidate['path'],
                                     'limiters': candidate['limiters']})
        # 只保留真正与改道抢占有关的线路：出现新占用者，且余量下降或有业务被替换挤出。
        margin_lost = row['baseline']['remaining'] - row['policy']['remaining']
        if margin_lost <= 0 and not displaced:
            continue
        squeezes.append({'link': row['id'], 'crossing': row['crossing'],
                         'baseline_remaining': row['baseline']['remaining'],
                         'policy_remaining': row['policy']['remaining'],
                         'margin_lost': margin_lost,
                         'new_consumers': new_consumers,
                         'displaced_consumers': displaced,
                         'squeezed_demands': squeezed})

    seen = set()
    for ticket in tickets:
        pol = ticket['policy']
        if pol['status'] != 'routed':
            continue
        for hop in pol.get('crossing_trace', ()):
            basis = hop.get('basis')
            # 只收录与某个正向禁用同名、但反向实际放行的区界穿越。
            if not hop.get('allowed'):
                continue
            key = (ticket['id'], hop['link'])
            if key in seen:
                continue
            seen.add(key)
            opposite = next((denial for denial in rule_denials
                             if denial['boundary'] == hop['boundary']
                             and denial['direction'] != hop['direction']), None)
            if opposite is None:
                continue
            reverse_allowed.append({
                'demand': ticket['id'], 'class': ticket['class'], 'link': hop['link'],
                'boundary': hop['boundary'], 'direction': hop['direction'],
                'basis': basis,
                'opposite_denial': {'rule_id': opposite['rule_id'],
                                    'direction': opposite['direction'],
                                    'demand': opposite['demand']},
            })

    return {'rule_blocked_routes': rule_denials, 'policy_detours': detours,
            'margin_squeezes': squeezes, 'reverse_allowed_crossings': reverse_allowed}


def run_policy(snapshot):
    graph = PolicyGraph(snapshot)
    book = PolicyBook(snapshot)
    ordered = sorted(snapshot['demands'], key=lambda demand: (_class_rank(demand['class']), demand['id']))

    baseline_ledger = _Ledger(graph)
    policy_ledger = _Ledger(graph)
    tickets = []
    for demand in ordered:
        base = _issue(graph, book, baseline_ledger, demand, enforce_policy=False)
        pol = _issue(graph, book, policy_ledger, demand, enforce_policy=True)
        tickets.append({'id': demand['id'], 'name': demand['name'], 'class': demand['class'],
                        'rate': demand['rate'], 'baseline': base, 'policy': pol})

    links = _link_rows(graph, baseline_ledger, policy_ledger)
    evidence = _evidence(snapshot, graph, tickets, links)
    summary = {
        'demands': len(tickets),
        'baseline_routed': sum(1 for ticket in tickets if ticket['baseline']['status'] == 'routed'),
        'policy_routed': sum(1 for ticket in tickets if ticket['policy']['status'] == 'routed'),
        'policy_blocked': sum(1 for ticket in tickets if ticket['policy']['status'] == 'blocked'),
        'rule_denial_events': len(evidence['rule_blocked_routes']),
        'detours': len(evidence['policy_detours']),
        'squeezed_links': len(evidence['margin_squeezes']),
        'reverse_allowed': len(evidence['reverse_allowed_crossings']),
    }
    return {'ruleset': POLICY_RULESET, 'summary': summary, 'tickets': tickets,
            'links': links, 'evidence': evidence}
