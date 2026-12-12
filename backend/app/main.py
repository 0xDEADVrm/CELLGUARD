"""CELLGUARD FastAPI application."""
from __future__ import annotations

import logging
import hmac
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import (admin, alerts, anomaly, auth, crypto, forensics, lab, localization, network, reports, rf, security,
                     signal, spectrum, live, field)
from app.core.config import get_settings
from app.core.db import init_db

log = logging.getLogger("cellguard")
logging.basicConfig(level=logging.INFO, format='{"ts":"%(asctime)s","level":"%(levelname)s","msg":%(message)s}')

settings = get_settings()


@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield


app = FastAPI(lifespan=lifespan, title="CELLGUARD API", version=settings.version,
              description="Cellular network security, signal intelligence & digital forensics platform. "
                          "All bundled data are SIMULATED (test PLMN 001-01); lab scenarios are isolated.",
              docs_url="/api/docs" if settings.env != "prod" else None, openapi_url="/api/openapi.json" if settings.env != "prod" else None)

app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                   allow_credentials=False, allow_methods=["GET", "POST", "PATCH", "PUT"],
                   allow_headers=["Authorization", "Content-Type"], expose_headers=["X-Manifest-SHA256", "X-Request-ID"])


@app.middleware("http")
async def gateway_guard(request: Request, call_next):
    """Engine mode: only the Laravel gateway (holding the shared token) may call /api/*."""
    if settings.gateway_token and request.url.path.startswith("/api/") and request.url.path != "/api/health":
        tok = request.headers.get("X-Gateway-Token", "")
        if not hmac.compare_digest(tok.encode(), settings.gateway_token.encode()):
            return JSONResponse({"detail": "engine reachable only via the CELLGUARD gateway"}, status_code=403)
        request.state.client_ip = request.headers.get("X-Gateway-Client-IP")
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > settings.max_upload_mb * 2**20 + 4096:
        return JSONResponse({"detail": "request too large"}, status_code=413)
    t0 = time.perf_counter()
    resp = await call_next(request)
    resp.headers["X-Request-ID"] = rid
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    if settings.env == "prod":
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    log.info('{"rid":"%s","method":"%s","path":"%s","status":%d,"ms":%.1f}', rid, request.method,
             request.url.path, resp.status_code, (time.perf_counter() - t0) * 1e3)
    return resp


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):  # safe errors: no stack traces to clients
    log.exception('"unhandled error"')
    return JSONResponse({"detail": "internal error"}, status_code=500)


for r in (auth, network, signal, spectrum, rf, crypto, security, anomaly, lab, forensics, alerts, reports, admin,
          localization, live, field):
    app.include_router(r.router)



# Optional: serve the built React app (single-process deployment). The SPA fallback returns
# index.html for client-side routes; /api/* is never shadowed.
_dist = settings.frontend_dist
if _dist and (_dist / "index.html").exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path == "api" or path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        f = (_dist / path).resolve()
        if path and f.is_file() and _dist.resolve() in f.parents:
            return FileResponse(f)
        return FileResponse(_dist / "index.html")
