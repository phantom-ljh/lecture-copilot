"""Single private workspace behind an HTTPS proxy; no client model installation."""
import hashlib
import hmac
import time
from urllib.parse import parse_qs, urlsplit

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

from lecture_copilot.config import settings

COOKIE = "__Host-lecture-session"
SESSION_SECONDS = 12 * 60 * 60
LOGIN = """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Lecture Copilot 登录</title><main><h1>课堂翻译</h1>
<p>识别和翻译由此服务端处理，无需在电脑上安装模型。
开启课堂录音后，音频将上传并保存在此服务端。</p>
<form method="post" action="/network/login"><label>访问口令
<input type="password" name="token" required minlength="32" maxlength="256"
autocomplete="current-password"></label><button>登录</button></form></main></html>"""
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
           "X-Content-Type-Options": "nosniff",
           "Content-Security-Policy": "default-src 'none'; form-action 'self'; "
                                      "base-uri 'none'; frame-ancestors 'none'"}


def signature(expires, token):
    return hmac.new(token.encode(), f"lecture-session-v1:{expires}".encode(),
                    hashlib.sha256).hexdigest()


def authenticated(cookie, token):
    try:
        expires, digest = cookie.split(".")
        deadline = int(expires)
        now = int(time.time())
        return (now < deadline <= now + SESSION_SECONDS
                and hmac.compare_digest(signature(expires, token), digest))
    except (AttributeError, ValueError):
        return False


class NetworkWorkspace:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        origin = settings.network_origin
        if origin is None or scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        request = Request(scope, receive)
        token = settings.network_access_token.get_secret_value()
        headers = request.headers
        # Duplicate host/origin headers are ambiguous at a proxy boundary.
        if (headers.getlist("host") != [urlsplit(origin).netloc]
                or (request.method not in {"GET", "HEAD", "OPTIONS"}
                    and headers.getlist("origin") != [origin])):
            response = JSONResponse({"detail": "联网请求来源无效。"}, 403, headers=HEADERS)
        elif request.url.path == "/network/login" and request.method == "GET":
            response = HTMLResponse(LOGIN, headers=HEADERS)
        elif request.url.path == "/network/login" and request.method == "POST":
            body = bytearray()
            oversized = False
            async for chunk in request.stream():
                if len(body) + len(chunk) > 1024:
                    oversized = True
                    break
                body.extend(chunk)
            supplied = ""
            if (not oversized and headers.get("content-type", "").split(";")[0]
                    == "application/x-www-form-urlencoded"):
                try:
                    fields = parse_qs(body.decode("ascii"), max_num_fields=2)
                    values = fields.get("token", [])
                    supplied = values[0] if len(values) == 1 else ""
                except (ValueError, UnicodeError):
                    pass
            if not hmac.compare_digest(supplied.encode(), token.encode()):
                response = HTMLResponse("登录失败，请返回重试。", 401, headers=HEADERS)
            else:
                expires = str(int(time.time()) + SESSION_SECONDS)
                response = RedirectResponse("/", 303, headers=HEADERS)
                response.set_cookie(COOKIE, f"{expires}.{signature(expires, token)}",
                                    max_age=SESSION_SECONDS, secure=True, httponly=True,
                                    samesite="strict", path="/")
        elif not authenticated(request.cookies.get(COOKIE), token):
            response = (RedirectResponse("/network/login", 303, headers=HEADERS)
                        if request.url.path == "/" and request.method == "GET"
                        else JSONResponse({"detail": "请先登录。"}, 401, headers=HEADERS))
        elif request.url.path == "/network/logout" and request.method == "POST":
            response = RedirectResponse("/network/login", 303, headers=HEADERS)
            response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
        else:
            await self.app(scope, receive, send)
            return
        await response(scope, receive, send)
