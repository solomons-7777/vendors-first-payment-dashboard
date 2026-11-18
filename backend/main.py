"""
FastAPI backend for the Government Payment Analytics Portal.

Run from the repository root:

    .venv/bin/uvicorn backend.main:app --reload --port 8000

The browser never calls this service directly. The Next.js server proxies
/api/* requests here and attaches the signed-in user's access token, so no
CORS configuration is needed and tokens stay out of browser JavaScript.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.routers import analytics, identity

log = logging.getLogger("backend")

app = FastAPI(title="Vendors First AP Analytics API")
app.include_router(identity.router)
app.include_router(analytics.router)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Users see a reference ID, never a stack trace; the trace goes to the
    protected application log under the same ID."""
    reference = uuid.uuid4().hex[:12]
    log.exception("Unhandled error [ref %s] on %s %s", reference, request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": {
                "code": "internal_error",
                "message": f"Something went wrong on our side. Contact support with reference {reference}.",
                "reference": reference,
            }
        },
    )


@app.get("/api/health")
def health():
    return {"status": "ok"}
