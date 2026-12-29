"""Optional lightweight Prometheus instrumentation.

Enabled via ``ENABLE_PROMETHEUS=true``. Kept import-light so the rest of the app
has no hard dependency on prometheus_client when the feature is off.
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

try:
    from prometheus_client import (
        CONTENT_TYPE_LATEST,
        Counter,
        Histogram,
        generate_latest,
    )

    _REQUESTS = Counter(
        "clinx_http_requests_total",
        "Total HTTP requests",
        ["method", "path", "status"],
    )
    _LATENCY = Histogram(
        "clinx_http_request_duration_ms",
        "HTTP request duration (ms)",
        ["method", "path"],
    )
    _AVAILABLE = True
except Exception:  # pragma: no cover - prometheus_client missing
    _AVAILABLE = False


def observe_request(method: str, path: str, status: int, elapsed_ms: float) -> None:
    if not _AVAILABLE:
        return
    _REQUESTS.labels(method=method, path=path, status=str(status)).inc()
    _LATENCY.labels(method=method, path=path).observe(elapsed_ms)


def metrics_endpoint(request: Request) -> Response:
    if not _AVAILABLE:
        return Response("prometheus_client not installed", status_code=501)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
