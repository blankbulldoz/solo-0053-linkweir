def risk_view(topology, slice_result):
    result = []
    for risk, members in sorted(topology.risks.items()):
        spans = set(members)
        crossing = [ticket['id'] for ticket in slice_result['tickets'] if spans.intersection(ticket['path'])]
        result.append({'id': risk, 'spans': members, 'crossing': crossing,
                       'available': [ident for ident in members if slice_result['links'][ident]['cap'] > 0],
                       'leased': sorted(ident for ident in members if ident in topology.lease_ids)})
    return result
