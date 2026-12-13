"""How responses are delivered (BP08): security headers, caching of static
files, and compression. No page content is decided here."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Pages built without inline scripts or inline event handlers. Staff pages
# still use both, so they keep a looser script rule until they are reworked.
_STRICT_PAGES = ("/orders", "/go/", "/my-area", "/districts", "/timeline", "/taluks", "/villages",
                 "/register", "/citizen/", "/dashboard", "/login", "/setup")

_POLICY = ("default-src 'self'; script-src {scripts}; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
           "font-src 'self'; connect-src 'self'; frame-src 'self'; frame-ancestors 'self'; object-src 'none'; "
           "base-uri 'self'; form-action 'self'")


@lru_cache(maxsize=None)
def asset(name: str) -> str:
    """Address of a static file that changes whenever its content does, so it
    can be cached for a year and still update at once."""
    digest = hashlib.sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:12]
    return f"/static/{name}?v={digest}"


class DeliveryHeaders:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]

        async def with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                headers.setdefault("X-Frame-Options", "SAMEORIGIN")
                headers.setdefault("Permissions-Policy", "geolocation=(self), camera=(), microphone=(), payment=()")
                if path.startswith("/static/"):
                    versioned = message["status"] in (200, 206, 304) and b"v=" in scope.get("query_string", b"")
                    headers["Cache-Control"] = "public, max-age=31536000, immutable" if versioned else "public, max-age=300"
                elif headers.get("content-type", "").startswith("text/html"):
                    strict = path == "/" or path.startswith(_STRICT_PAGES)
                    headers.setdefault("Content-Security-Policy", _POLICY.format(
                        scripts="'self'" if strict else "'self' 'unsafe-inline'"))
                    headers.setdefault("Cache-Control", "private, no-cache")
            await send(message)

        await self.app(scope, receive, with_headers)


def install(app: FastAPI) -> None:
    # PDFs are already compressed inside; squeezing them again only costs time.
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6,
                       exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/pdf"))
    app.add_middleware(DeliveryHeaders)
