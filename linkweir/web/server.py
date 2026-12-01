from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..domain.validation import InputError
from ..vault.folder import IntegrityError, Missing
from .assets import serve_asset
from .endpoints import handle_api
from .httpio import respond


def create_server(host, port, app, quiet=False):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(15)
            super().setup()

        def log_message(self, fmt, *args):
            if not quiet:
                super().log_message(fmt, *args)

        def handle_request(self, write):
            try:
                path = self.path.partition("?")[0].strip('/')
                parts = path.split('/') if path else []
                if not write and serve_asset(self, parts):
                    return
                handle_api(self, parts, write)
            except InputError as exc:
                respond(self, 400, {'error': str(exc)})
            except Missing as exc:
                respond(self, 404, {'error': str(exc)})
            except IntegrityError as exc:
                respond(self, 409, {'error': str(exc)})
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                return
            except OSError as exc:
                self.log_error('local I/O error: %s', exc)
                respond(self, 500, {'error': '本地证据目录读写失败'})
            except Exception as exc:  # 计算或内部规约异常不应中断连接
                self.log_error('api error: %s', exc)
                respond(self, 500, {'error': '试算服务内部错误，请保留输入后重试'})

        def do_GET(self):
            self.handle_request(False)

        def do_POST(self):
            self.handle_request(True)

    Handler.app = app
    return ThreadingHTTPServer((host, port), Handler)
