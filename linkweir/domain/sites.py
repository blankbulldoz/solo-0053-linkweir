from .validation import code, entries, integer, record, text, unique


def read_sites(value):
    sites = []
    for row in entries(value, '站点', 64):
        record(row, '站点')
        ident = code(row.get('id'), '站点 ID')
        sites.append({
            'id': ident, 'name': text(row.get('name', ident), '站点名称'),
            'x': integer(row.get('x'), '横坐标', 0, 100),
            'y': integer(row.get('y'), '纵坐标', 0, 100),
        })
    unique(sites, '站点')
    return sorted(sites, key=lambda site: site['id'])
