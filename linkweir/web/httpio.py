import json

from ..domain.validation import InputError
from ..vault.canonical import encode

MAX_INPUT = 1_000_000


def read_json(handler):
    if handler.headers.get_content_type() != 'application/json':
        raise InputError('请求需要 JSON 内容类型')
    try:
        length = int(handler.headers.get('Content-Length', ''))
    except ValueError:
        raise InputError('请求长度无效') from None
    if not 0 < length <= MAX_INPUT or handler.headers.get('Transfer-Encoding'):
        raise InputError('请求体必须为 1–1000000 字节')
    try:
        data = handler.rfile.read(length)
        if len(data) != length:
            raise InputError('请求体不完整')
        return json.loads(data)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise InputError('JSON 内容无效') from exc


def send(handler, status, body, content_type, filename=None):
    handler.send_response(status)
    handler.send_header('Content-Type', content_type)
    handler.send_header('Content-Length', str(len(body)))
    handler.send_header('X-Content-Type-Options', 'nosniff')
    handler.send_header('Content-Security-Policy', "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'")
    handler.send_header('Cache-Control', 'no-store')
    if filename:
        handler.send_header('Content-Disposition', f'attachment; filename="{filename}"')
    handler.end_headers()
    handler.wfile.write(body)


def respond(handler, status, payload, filename=None):
    send(handler, status, encode(payload), 'application/json; charset=utf-8', filename)
