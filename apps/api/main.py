"""API entry point: `uvicorn apps.api.main:app`."""

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from apps.api.audit_routes import router as audit_router
from apps.api.auth_routes import router as auth_router
from apps.api.connectors_routes import router as connectors_router
from apps.api.customer_routes import router as customer_router
from apps.api.gmail_routes import router as gmail_router
from apps.api.ingest_routes import router as ingest_router
from apps.api.message_routes import router as message_router
from apps.api.ops_routes import router as ops_router
from apps.api.policy_routes import router as policy_router
from apps.api.review_routes import router as review_router
from apps.api.settings_routes import router as settings_router
from apps.api.spam_routes import router as spam_router
from apps.api.stats_routes import router as stats_router
from apps.api.stubs import router as stub_router
from apps.api.team_routes import router as team_router
from apps.api.trace_routes import router as trace_router
from zyrox.auth.errors import AuthError
from zyrox.common.log_redaction import RedactQueryFilter

# One-time OAuth values in a callback URL must not reach the access log.
logging.getLogger("uvicorn.access").addFilter(RedactQueryFilter())

app = FastAPI(title="MailDesk AI API", version="0.1.0")
# Stubs must come after any real route, so that a real route wins.


@app.exception_handler(AuthError)
def auth_problem(_: Request, error: AuthError) -> JSONResponse:
    """RFC 9457 problem details, as docs/03-api-contract.md describes."""
    body = {
        "type": "about:blank",
        "title": error.code,
        "status": error.status,
        "detail": error.detail,
        "code": error.code,
    }
    return JSONResponse(body, status_code=error.status, media_type="application/problem+json")


class Health(BaseModel):
    status: str


@app.get("/healthz")
def healthz() -> Health:
    """Liveness only: it does not check the database or other services."""
    return Health(status="ok")


app.include_router(audit_router)
app.include_router(auth_router)
app.include_router(connectors_router)
app.include_router(customer_router)
app.include_router(gmail_router)
app.include_router(ingest_router)
app.include_router(message_router)
app.include_router(ops_router)
app.include_router(policy_router)
app.include_router(review_router)
app.include_router(settings_router)
app.include_router(spam_router)
app.include_router(stats_router)
app.include_router(team_router)
app.include_router(trace_router)
app.include_router(stub_router)
