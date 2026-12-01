import json
from pathlib import Path

from ..vault.folder import Missing
from .httpio import read_json, respond

EXAMPLE = Path(__file__).resolve().parents[2] / 'examples' / 'strait.json'
QUOTA = Path(__file__).resolve().parents[2] / 'examples' / 'quota.json'
LUXIA = Path(__file__).resolve().parents[2] / 'examples' / 'luxia.json'


def handle_api(handler, parts, write):
    app = handler.app
    if not write and parts == ['api', 'example']:
        respond(handler, 200, json.loads(EXAMPLE.read_bytes()))
    elif not write and parts == ['api', 'quota-example']:
        respond(handler, 200, json.loads(QUOTA.read_bytes()))
    elif not write and parts == ['api', 'luxia-example']:
        respond(handler, 200, json.loads(LUXIA.read_bytes()))
    elif parts == ['api', 'topologies']:
        if write:
            respond(handler, 201, app.import_snapshot(read_json(handler)))
        else:
            respond(handler, 200, {'ids': app.vault.keys('topologies')})
    elif not write and len(parts) == 3 and parts[:2] == ['api', 'topologies']:
        respond(handler, 200, app.topology(parts[2]))
    elif not write and len(parts) == 4 and parts[:2] == ['api', 'revisions']:
        respond(handler, 200, app.revisions(*parts[2:]))
    elif write and parts == ['api', 'derive']:
        respond(handler, 200, app.derive(read_json(handler)))
    elif write and parts in (['api', 'draft'], ['api', 'rehearse'], ['api', 'archive']):
        payload = read_json(handler)
        if parts[1] == 'draft':
            _, _, plan = app.draft(payload)
            respond(handler, 200, {'plan': plan})
        else:
            respond(handler, 201 if parts[1] == 'archive' else 200,
                    app.rehearse(payload, parts[1] == 'archive'))
    elif not write and parts == ['api', 'archive']:
        respond(handler, 200, {'ids': app.vault.keys('records')})
    elif not write and len(parts) in (3, 4) and parts[:2] == ['api', 'archive']:
        match parts[2:]:
            case [ident]:
                respond(handler, 200, app.artifact(ident))
            case [ident, 'download']:
                respond(handler, 200, app.artifact(ident), f'linkweir-{ident}.json')
            case [ident, 'verify']:
                respond(handler, 200, app.verify(ident))
            case _:
                raise Missing('入口不存在')
    elif write and parts == ['api', 'quota']:
        respond(handler, 200, app.quota(read_json(handler)))
    elif write and parts == ['api', 'assess']:
        respond(handler, 200, app.assess(read_json(handler), seal=False))
    elif parts == ['api', 'assessments']:
        if write:
            respond(handler, 201, app.assess(read_json(handler)))
        else:
            respond(handler, 200, {'ids': app.vault.keys('assessments')})
    elif not write and len(parts) == 3 and parts[:2] == ['api', 'assessments']:
        respond(handler, 200, app.assessment(parts[2]))
    elif not write and len(parts) == 4 and parts[:2] == ['api', 'assessments'] and parts[3] == 'verify':
        respond(handler, 200, app.verify_assessment(parts[2]))
    elif not write and len(parts) == 5 and parts[:2] == ['api', 'assessments'] and parts[3] == 'groups':
        respond(handler, 200, app.verify_group(parts[2], parts[4]))
    elif write and len(parts) == 4 and parts[:2] == ['api', 'assessments'] and parts[3] == 'reviews':
        respond(handler, 201, app.append_review(parts[2], read_json(handler)))
    else:
        raise Missing('入口不存在')
