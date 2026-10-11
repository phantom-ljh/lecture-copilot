"""Compress only text-free capture progress; browser fetch decodes transparently."""
import re

from starlette.middleware.gzip import GZipMiddleware


class CaptionProgressCompression:
    def __init__(self, app, prefix):
        self.app = app
        self.path = re.compile(re.escape(prefix) + r'/captures/[0-9a-fA-F-]{36}/progress$')
        self.compressed = GZipMiddleware(app, minimum_size=1024, compresslevel=3)

    async def __call__(self, scope, receive, send):
        selected = (scope['type'] == 'http' and scope['method'] == 'GET'
                    and self.path.fullmatch(scope['path']))
        await (self.compressed if selected else self.app)(scope, receive, send)
