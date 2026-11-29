from heapq import heappop, heappush


def shortest(topology, source, target, allowed):
    start = (0, 0, ())
    queue = [(*start, source)]
    best = {source: start}
    while queue:
        delay, hops, path, site = heappop(queue)
        if best[site] != (delay, hops, path):
            continue
        if site == target:
            return delay, path
        for edge in topology.adjacency.get(site, ()):
            target_site = edge['target']
            if not allowed(edge['id']):
                continue
            candidate = (delay + edge['delay'], hops + 1, (*path, edge['id']))
            if target_site not in best or candidate < best[target_site]:
                best[target_site] = candidate
                heappush(queue, (*candidate, target_site))
    return None
