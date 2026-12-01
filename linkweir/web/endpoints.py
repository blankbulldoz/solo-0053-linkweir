import json
from pathlib import Path

from ..vault.folder import Missing
from .httpio import read_json, respond

EXAMPLE = Path(__file__).resolve().parents[2] / 'examples' / 'strait.json'


def handle_api(handler, parts, write):
    app = handler.app
    if parts == ['api', 'example'] and not write:
        respond(handler, 200, json.loads(EXAMPLE.read_bytes()))
    elif parts == ['api', 'topologies']:
        if write:
            respond(handler, 201, app.import_snapshot(read_json(handler)))
        else:
            respond(handler, 200, {'ids': app.vault.keys('topologies')})
    elif len(parts) == 3 and parts[:2] == ['api', 'topologies'] and not write:
        respond(handler, 200, app.topology(parts[2]))
    elif len(parts) == 4 and parts[:2] == ['api', 'revisions'] and not write:
        respond(handler, 200, app.revisions(*parts[2:]))
    elif parts in (['api', 'draft'], ['api', 'rehearse'], ['api', 'archive']) and write:
        payload = read_json(handler)
        if parts[1] == 'draft':
            _, _, plan = app.draft(payload)
            respond(handler, 200, {'plan': plan})
        else:
            seal = parts[1] == 'archive'
            respond(handler, 201 if seal else 200, app.rehearse(payload, seal))
    elif parts == ['api', 'drill', 'groups'] and write:
        respond(handler, 200, app.drill_groups(read_json(handler)))
    elif parts == ['api', 'drill', 'group'] and write:
        respond(handler, 200, app.drill_group(read_json(handler)))
    elif parts == ['api', 'drill', 'batch'] and write:
        respond(handler, 200, app.drill_batch(read_json(handler)))
    elif len(parts) in (4, 5) and parts[:3] == ['api', 'drill', 'runs'] and not write:
        ident = parts[3]
        tail = parts[4:]
        if not tail:
            respond(handler, 200, app.drill_run(ident))
        elif tail == ['download']:
            respond(handler, 200, app.drill_run(ident), f'linkweir-drill-{ident}.json')
        elif tail == ['verify']:
            respond(handler, 200, app.drill_verify(ident))
        else:
            raise Missing('入口不存在')
    elif parts == ['api', 'archive'] and not write:
        respond(handler, 200, {'ids': app.vault.keys('records')})
    elif len(parts) in (3, 4) and parts[:2] == ['api', 'archive'] and not write:
        parts = parts[2:]
        match parts:
            case [ident]:
                respond(handler, 200, app.artifact(ident))
            case [ident, 'download']:
                respond(handler, 200, app.artifact(ident), f'linkweir-{ident}.json')
            case [ident, 'verify']:
                respond(handler, 200, app.verify(ident))
            case _:
                raise Missing('入口不存在')
    else:
        raise Missing('入口不存在')
