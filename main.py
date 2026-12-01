"""X (Twitter) Cookie API — FastAPI mirror of X API v2.

Mounts router modules per resource family. App-wide concerns (lifespan,
OpenAPI auto-tagging, security headers) live in `app.openapi_tags` +
`app.security`. Helpers split into `app.config`, `app.auth`, `app.clients`,
`app.responses`, `app.client_pool`, `app.response_cache`, `app.retry`.

Run:
    uvicorn main:app --host 127.0.0.1 --port 8000

Environment variables (optional):
    ADMIN_TOKEN          — required header value untuk /admin/stats
    PROXY_LIST           — comma-separated proxy URLs (rotates per request)
    ALLOWED_ORIGINS      — CORS allowlist (comma-separated)
    ENABLE_RAW           — 0 to disable ?raw=1 in prod (default 1)
    MAX_BODY_SIZE        — bytes (default 1048576 = 1 MB)
    RESPONSE_CACHE_TTL   — seconds (default 30; 0 disables)
    RETRY_MAX_ATTEMPTS   — default 3
    CLIENT_POOL_MAX      — max pooled sessions (default 50)
    CLIENT_POOL_TTL      — pool entry TTL seconds (default 600)
"""

from __future__ import annotations

# ── Muat .env SEBELUM import apa pun dari app.* ─────────────────────
# app/config.py membaca env (PROXY_LIST, ADMIN_TOKEN, MEDIA_PROXY_EXEMPT,
# dst) SAAT IMPORT. Unit systemd tidak punya EnvironmentFile, dan main.py
# tidak pernah memuat .env — akibatnya SELURUH isi .env tidak pernah aktif
# (terbukti: PROXY_LIST terpasang di .env tapi semua request keluar direct
# dari IP VPS -> rate limit). setdefault: env asli (systemd/shell) menang.
import os as _os
import re as _re_env
from pathlib import Path as _Path

def _parse_env_value(raw_val: str) -> str:
    """Parse nilai `.env` tanpa merusak kutip per-entri pada `PROXY_LIST` ber-koma."""
    v = (raw_val or "").strip()
    in_sq = False
    in_dq = False
    for idx, ch in enumerate(v):
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif ch == "#" and not in_sq and not in_dq and idx > 0 and v[idx - 1].isspace():
            v = v[:idx].rstrip()
            break
    while len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'") and v[0] not in v[1:-1]:
        v = v[1:-1]
    return v


_env_file = _Path(__file__).resolve().parent / ".env"
if _env_file.is_file():
    for _line in _env_file.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _k, _v = _line.split("=", 1)
        _os.environ.setdefault(_k.strip(), _parse_env_value(_v))

import logging
import secrets
import uuid as _uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.exception_handlers import http_exception_handler
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from playwright_search import PlaywrightPool

from app.client_pool import ClientPool
from app.observability import install_observability
from app.openapi_tags import OPENAPI_TAGS, install_auto_tagger
from app.routers import (
    birdwatch,
    bookmarks,
    communities,
    dm,
    infra,
    lists,
    media,
    spaces,
    timelines,
    trends,
    tweets,
    users,
)
from app.security import install_security_middleware

DOCS_UI_DIR = Path(__file__).parent / "docs-ui"
DOCS_UI_DIST = DOCS_UI_DIR / "dist"
# Auto-prefer pre-compiled dist/ (esbuild output, no Babel) kalau ada.
DOCS_UI_SERVE = DOCS_UI_DIST if DOCS_UI_DIST.is_dir() else DOCS_UI_DIR


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Startup pre-warm + graceful shutdown.

    Shutdown order: Playwright browser → ClientPool → SessionStore.
    Each step is isolated so one stuck component doesn't block others from closing.
    """
    # Pre-warm di background — non-blocking startup.
    import asyncio

    asyncio.create_task(PlaywrightPool.get().warmup())
    yield
    # Graceful shutdown — ordered, isolated
    shutdown_log = logging.getLogger("xapi.shutdown")

    # 1. XChat persistent contexts DULUAN — mereka diluncurkan lewat driver
    #    PlaywrightPool; kalau driver distop duluan, transportnya mati
    #    (TargetClosedError) dan ctx.close() tak bisa flush storage unlock
    #    E2EE ke disk (unlock bisa hilang tiap restart).
    try:
        from playwright_search import XChatContextPool
        await asyncio.wait_for(XChatContextPool.get().close_all(), timeout=10.0)
        shutdown_log.info("xchat persistent contexts closed")
    except asyncio.TimeoutError:
        shutdown_log.warning("xchat persistent contexts close timed out after 10s")
    except Exception:
        shutdown_log.exception("xchat persistent contexts close failed")

    # 2. Playwright driver + shared browser (terakhir — semua context sudah tutup)
    try:
        await asyncio.wait_for(PlaywrightPool.get().close(), timeout=10.0)
        shutdown_log.info("playwright closed")
    except asyncio.TimeoutError:
        shutdown_log.warning("playwright close timed out after 10s")
    except Exception:
        shutdown_log.exception("playwright close failed")

    # 3. Client pool (depends on nothing after PW is done)
    try:
        await asyncio.wait_for(ClientPool.get().close_all(), timeout=5.0)
        shutdown_log.info("client pool closed")
    except asyncio.TimeoutError:
        shutdown_log.warning("client pool close timed out after 5s")
    except Exception:
        shutdown_log.exception("client pool close failed")


app = FastAPI(
    title="X (Twitter) Cookie API",
    description=(
        "Mirror X API v2 pakai cookie `auth_token` (web session) — tanpa OAuth2 / dev portal.\n\n"
        "**Auth:** Header `Authorization: Bearer <auth_token>` atau Query `?auth_token=...`.\n"
        "**Raw payload:** Tambahkan `?raw=1` untuk bypass formatter v2 → dapat payload mentah X "
        "(disabled di prod via `ENABLE_RAW=0`).\n\n"
        "Endpoint X Enterprise tier (Streams, Compliance, Webhooks, Account Activity, "
        "Search Counts/All, Insights, Analytics, News, Media library) sudah dihapus karena "
        "butuh OAuth2 app-only bearer + subscription dev portal."
    ),
    version="2.4.0",
    lifespan=lifespan,
    openapi_tags=OPENAPI_TAGS,
    docs_url=None,
    redoc_url=None,
)


# Custom Swagger/ReDoc HTML — pakai unpkg.com (sudah whitelisted di CSP),
# bukan default cdn.jsdelivr.net. Pin versi mayor supaya cache stabil.
_SWAGGER_JS = "https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"
_SWAGGER_CSS = "https://unpkg.com/swagger-ui-dist@5/swagger-ui.css"
_REDOC_JS = "https://unpkg.com/redoc@2/bundles/redoc.standalone.js"


@app.get("/docs", include_in_schema=False)
async def _swagger_ui():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} - Swagger UI",
        swagger_js_url=_SWAGGER_JS,
        swagger_css_url=_SWAGGER_CSS,
    )


@app.get("/redoc", include_in_schema=False)
async def _redoc_ui():
    return get_redoc_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} - ReDoc",
        redoc_js_url=_REDOC_JS,
    )

# Per-worker identity — generated at startup for cache-fragmentation diagnostics.
WORKER_ID: str = _uuid.uuid4().hex[:8]


# Mount routers — order doesn't matter, but listed by tag priority.
app.include_router(infra.router)
app.include_router(trends.router)
app.include_router(users.router)
app.include_router(tweets.router)
app.include_router(timelines.router)
app.include_router(lists.router)
app.include_router(bookmarks.router)
app.include_router(communities.router)
app.include_router(birdwatch.router)
app.include_router(dm.router)
app.include_router(spaces.router)
app.include_router(media.router)


install_security_middleware(app)
install_auto_tagger(app)
install_observability(app)


@app.exception_handler(StarletteHTTPException)
async def _api_404_handler(request, exc):
    """Return JSON 404 untuk path API; biarin static mount handle path lain.

    Tanpa handler ini, /2/typo dan /login (POST salah method) bisa "kena"
    StaticFiles fallback ke index.html — confusing buat API client.
    """
    p = request.url.path
    if exc.status_code == 404 and (p.startswith("/2/") or p in ("/login", "/info", "/search", "/admin/stats", "/docs", "/openapi.json", "/redoc")):
        from app.errors import build_error
        return JSONResponse(
            status_code=404,
            content=build_error("INFRA_NOT_FOUND", method=request.method, path=p),
        )
    # Default: re-raise untuk dapet HTML dari static mount, atau
    # default Starlette response.
    return await http_exception_handler(request, exc)


@app.exception_handler(Exception)
async def _global_500_handler(request, exc):
    """Catch unhandled exceptions — return consistent JSON."""
    import logging
    logging.getLogger("xapi").exception("Unhandled exception: %s", exc)
    from app.errors import build_error
    return JSONResponse(
        status_code=500,
        content=build_error("INFRA_INTERNAL_ERROR"),
    )


# Static docs-ui at `/`. Prefer pre-compiled dist/ kalau ada (no Babel) —
# fallback ke source files (in-browser babel-standalone) untuk dev.
if DOCS_UI_SERVE.is_dir():
    from starlette.responses import Response as StarletteResponse

    class CachedStaticFiles(StaticFiles):
        """StaticFiles + Cache-Control headers untuk asset deterministik.

        - HTML (index.html): no-cache, must-revalidate (always-fresh shell)
        - bundle.js (esbuild output): immutable 1 year (versioned via build hash)
        - CSS/JSX/data.js: no-cache + ETag (revalidate every load, cheap 304s
          kalau gak berubah). Bikin perubahan style/data langsung kelihatan
          tanpa hard-reload. Cocok untuk dev + tetap aman buat prod (tetap
          hemat bandwidth via 304).
        """
        async def get_response(self, path: str, scope):
            response = await super().get_response(path, scope)
            if isinstance(response, StarletteResponse) and response.status_code == 200:
                if path.endswith("bundle.js"):
                    # esbuild bundle: deterministic, safe long cache.
                    response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
                else:
                    # HTML / CSS / JSX / data.js → always revalidate via ETag.
                    response.headers["Cache-Control"] = "no-cache, must-revalidate"
            return response

    app.mount("/", CachedStaticFiles(directory=str(DOCS_UI_SERVE), html=True), name="docs-ui")


if __name__ == "__main__":
    import os
    import sys
    import uvicorn

    workers = int(os.environ.get("WEB_CONCURRENCY", "1"))
    if workers > 1:
        sys.stderr.write(
            f"[Xapi WORKER={WORKER_ID}] WARNING: Xapi caches (SessionStore, ResponseCache, "
            f"ClientPool) are per-worker in-memory. With WEB_CONCURRENCY={workers} each worker "
            f"has duplicate cache → ~{workers}x memory + ~{workers-1}x cache miss antar worker. "
            f"Recommended: workers=1 + horizontal scale via reverse proxy/multiple instances.\n"
        )
    sys.stderr.write(
        f"[Xapi WORKER={WORKER_ID}] Starting on 0.0.0.0:8000 "
        f"(WEB_CONCURRENCY={workers})\n"
    )
    import uvicorn.config as _uv_config
    config = _uv_config.Config(
        app=app,
        host=os.environ.get("API_HOST", "127.0.0.1"),
        port=8000,
        workers=workers,
        server_header=False,
        # uvicorn access log mencantumkan query string penuh → membocorkan
        # `?dm_pin=`/`?auth_token=` ke journald/console. Observability cukup
        # dari AccessLogMiddleware (JSON, path-only, tanpa query string).
        access_log=False,
    )
    server = uvicorn.Server(config=config)
    server.run()
