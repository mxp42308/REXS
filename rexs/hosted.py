"""One password-protected worker, served behind an HTTPS reverse proxy."""
import hashlib
import secrets
import time
from collections import OrderedDict
from urllib.parse import parse_qs

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

COOKIE = "__Host-rexs"
LIFETIME = 12 * 3600
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
SCREEN = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Sign in | REXS</title>
<style>*{box-sizing:border-box}body{background:#0a0a0a;color:#ccc;font:14px/1.5 monospace;margin:0;min-height:100svh;display:grid;place-items:center}main{width:min(90vw,24rem)}label,input,button{display:block;margin:.75rem 0}input,button{background:#111;border:1px solid #777;color:#eee;padding:.7rem;font:inherit}input{width:100%}button{cursor:pointer}p{color:#faa}</style>
<main><h1>REXS</h1><pre>+-- sign in --+</pre><form method="post" action="/login">
<label for="password">Password</label><input id="password" type="password" name="password" autocomplete="current-password" required autofocus>
<button>Sign in -&gt;</button></form>{message}</main></html>"""


def page(message="", status=200):
    return HTMLResponse(SCREEN.replace("{message}", message), status_code=status, headers=HEADERS)


def protect(app, host, password):
    if not host or len(password) < 16:
        raise ValueError("Set REXS_HOST and a REXS_PASSWORD of at least 16 characters.")
    digest = hashlib.sha256(password.encode()).digest()
    sessions = OrderedDict()
    failures = OrderedDict()

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        now = time.monotonic()
        for records in (sessions, failures):
            while records and next(iter(records.values()))[0] <= now:
                records.popitem(last=False)
        path = request.url.path
        if path == "/login" and request.method == "POST":
            expected_origin = "https://" + host
            if host == "localhost" and request.url.scheme == "http":
                expected_origin = str(request.base_url).rstrip("/")
            if request.headers.get("origin") != expected_origin:
                return page("<p>Open the sign-in page and retry.</p>", 403)
            source = request.client.host if request.client else ""
            expiry, attempts = failures.get(source, (now + 300, 0))
            if attempts >= 10:
                return page("<p>Too many attempts. Try again in five minutes.</p>", 429)
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > 2048:
                    return page("<p>Password is too long.</p>", 413)
                body.extend(chunk)
            values = parse_qs(body.decode("utf-8", errors="replace")).get("password", [])
            if len(values) != 1 or not secrets.compare_digest(hashlib.sha256(values[0].encode()).digest(), digest):
                failures[source] = (expiry, attempts + 1)
                return page("<p>Incorrect password.</p>", 401)
            failures.pop(source, None)
            token = secrets.token_urlsafe(32)
            sessions[token] = (now + LIFETIME,)
            response = RedirectResponse("/", 303, headers=HEADERS)
            response.set_cookie(COOKIE, token, max_age=LIFETIME, secure=True, httponly=True, samesite="strict", path="/")
            return response
        if request.cookies.get(COOKIE) not in sessions:
            if request.method == "GET" and (path in ("/", "/login") or "text/html" in request.headers.get("accept", "")):
                return page()
            return JSONResponse({"detail": "Sign in to REXS."}, 401, headers=HEADERS)
        return await call_next(request)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[host])
