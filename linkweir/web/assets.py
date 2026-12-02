from pathlib import Path

from .httpio import send

WEB = Path(__file__).resolve().parent
MIME = {'.css': 'text/css', '.js': 'text/javascript'}


def serve_asset(handler, parts):
    if not parts:
        send(handler, 200, (WEB / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        return True
    if parts == ['night.html']:
        send(handler, 200, (WEB / 'night.html').read_bytes(), 'text/html; charset=utf-8')
        return True
    if len(parts) == 2 and parts[0] == 'static':
        file = WEB / 'static' / parts[1]
        if file.name.startswith('.') or file.suffix not in MIME or not file.is_file():
            return False
        send(handler, 200, file.read_bytes(), MIME[file.suffix] + '; charset=utf-8')
        return True
    return False
