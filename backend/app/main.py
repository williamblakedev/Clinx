import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .db import init_db
from .routers import assistant as assistant_router
from .routers import audit as audit_router
from .routers import auth as auth_router
from .routers import codes as codes_router
from .routers import documents as documents_router
from .routers import exports as exports_router
from .routers import metrics as metrics_router
from .storage import ensure_bucket

settings = get_settings()
logger = logging.getLogger("clinx.request")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Bootstrap: create tables + audit guard + run migrations, seed admin, ensure bucket.
    init_db()
    from .auth.seed import seed_admin

    seed_admin()
    try:
        ensure_bucket()
    except Exception:
        # MinIO may not be ready yet; the upload path also ensures the bucket.
        pass
    yield


app = FastAPI(title="Clinx", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_logging(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - start) * 1000
    logger.info(
        "%s %s -> %s (%.1fms)",
        request.method,
        request.url.path,
        response.status_code,
        elapsed_ms,
    )
    if settings.enable_prometheus:
        from .observability import observe_request

        observe_request(request.method, request.url.path, response.status_code, elapsed_ms)
    return response


app.include_router(auth_router.router)
app.include_router(documents_router.router)
app.include_router(codes_router.router)
app.include_router(assistant_router.router)
app.include_router(audit_router.router)
app.include_router(audit_router.org_router)
app.include_router(metrics_router.router)
app.include_router(exports_router.router)


@app.get("/health", tags=["meta"])
def health() -> dict:
    return {"status": "ok"}


if settings.enable_prometheus:
    from .observability import metrics_endpoint

    app.add_route("/metrics/prometheus", metrics_endpoint)
