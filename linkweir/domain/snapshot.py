from .corridors import read_corridors
from .demand import read_demands
from .pairdemand import read_pair_demands
from .sites import read_sites
from .spans import read_spans
from .validation import InputError, record, text


def read_snapshot(value):
    row = record(value, '拓扑')
    if type(row.get('version')) is not int or row['version'] != 1:
        raise InputError('拓扑规约版本必须为 1')
    sites = read_sites(row.get('sites'))
    if len(sites) < 2:
        raise InputError('至少需要两个站点')
    site_ids = {site['id'] for site in sites}
    spans = read_spans(row.get('spans'), site_ids)
    span_ids = {span['id'] for span in spans}
    corridors = read_corridors(row.get('corridors', []), {span['id']: span for span in spans})
    return {
        'version': 1, 'name': text(row.get('name'), '拓扑名称'), 'sites': sites,
        'spans': spans, 'corridors': corridors,
        'demands': read_demands(row.get('demands'), site_ids),
        'pair_demands': read_pair_demands(row.get('pair_demands', []), site_ids, corridors),
    }
