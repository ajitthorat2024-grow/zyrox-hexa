"""Dashboard API surface, without any logic yet.

These routes exist so the OpenAPI schema, and so the dashboard's typed client, can be generated
before the backend is built. Every one answers 501. Each milestone replaces its stubs with real
routes, including the role checks.
"""

import inspect
from collections.abc import Callable
from datetime import date
from typing import Annotated, Any, NoReturn, get_args, get_origin

from fastapi import APIRouter, HTTPException, Query

from apps.api import schemas as s

router = APIRouter(prefix="/api/v1")


def _not_built() -> NoReturn:
    raise HTTPException(status_code=501, detail="Not built yet")


def _handler(*arguments: inspect.Parameter) -> Callable[..., None]:
    """A handler that answers 501 and declares its inputs (FastAPI reads the signature)."""

    def handler(**_: object) -> None:
        _not_built()

    handler.__signature__ = inspect.Signature(list(arguments))  # type: ignore[attr-defined]
    return handler


def _argument(
    name: str, annotation: Any, default: Any = inspect.Parameter.empty
) -> inspect.Parameter:
    return inspect.Parameter(
        name, inspect.Parameter.KEYWORD_ONLY, annotation=annotation, default=default
    )


def _stub(
    method: str,
    path: str,
    response: Any = None,
    body: Any = None,
    status: int = 200,
    query: dict[str, Any] | None = None,
    openapi_extra: dict[str, Any] | None = None,
) -> None:
    """Register one route. `response=None` means no response body."""
    slug = path.strip("/").translate(str.maketrans("/-.", "___", "{}"))
    name = f"{method.lower()}_{slug}"
    arguments = [_argument(part[1:-1], str) for part in path.split("/") if part.startswith("{")]
    for key, annotation in (query or {}).items():
        plain = get_args(annotation)[0] if get_origin(annotation) is Annotated else annotation
        optional = type(None) in get_args(plain)
        arguments.append(_argument(key, annotation, None if optional else inspect.Parameter.empty))
    if body is not None:
        arguments.append(_argument("payload", body))
    router.add_api_route(
        path,
        _handler(*arguments),
        methods=[method],
        response_model=response,
        status_code=204 if response is None and status == 200 else status,
        name=name,
        operation_id=name,
        tags=[path.split("/")[1]],
        responses={"4XX": {"model": s.Problem}},
        openapi_extra=openapi_extra,
    )


# Lists with filters. `cursor` and `limit` page through them.
_PAGING: dict[str, Any] = {"cursor": str | None, "limit": int | None}

_stub("GET", "/stats/overview", s.OverviewStats, query={"range": s.Range})
_stub("GET", "/stats/hourly", s.HourlyStats, query={"date": date | None})
_stub("GET", "/stats/outcomes", s.OutcomeStats, query={"range": s.Range})
_stub(
    "GET",
    "/messages/topic-counts",
    dict[str, int],
    query={"range": s.Range | None},
)
_stub(
    "GET",
    "/messages",
    s.Page[s.MessageSummary],
    query={"topic": str | None, "status": s.MessageStatus | None, "q": str | None, **_PAGING},
)
_stub(
    "GET",
    "/review-items",
    s.Page[s.ReviewItem],
    query={"status": str | None, **_PAGING},
)
_stub("GET", "/spam", s.Page[s.SpamItem], query={"reason": s.SpamReason | None, **_PAGING})
_stub(
    "GET",
    "/conversations",
    s.Page[s.Conversation],
    query={"status": s.ChatStatus | None, **_PAGING},
)
_AUDIT_FILTERS: dict[str, Any] = {
    "channel": s.Channel | None,
    "result": s.AuditResult | None,
    "from_date": Annotated[date | None, Query(alias="from")],
    "to_date": Annotated[date | None, Query(alias="to")],
    "q": str | None,
}
_stub("GET", "/audit-events", s.Page[s.AuditEvent], query={**_AUDIT_FILTERS, **_PAGING})
_stub("GET", "/audit-events/export.csv", query=_AUDIT_FILTERS, status=200)
# A file upload, declared by hand until the real route parses it.
_UPLOAD = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}
_stub("POST", "/kb/documents", s.KbDocument, openapi_extra=_UPLOAD)

# Auth
_stub("POST", "/auth/login", s.LoginResponse, s.LoginRequest)
_stub("POST", "/auth/mfa/verify", s.Me, s.MfaRequest)
_stub("POST", "/auth/logout")
_stub("POST", "/auth/password/forgot", None, s.ForgotPasswordRequest, status=202)
_stub("GET", "/me", s.Me)

# Overview
_stub("GET", "/aiops/health", s.AiHealth)

# Inbox
_stub("GET", "/messages/{id}", s.MessageDetail)
_stub("GET", "/attachments/{id}/url", s.SignedUrl)
_stub("POST", "/messages/{id}/corrections", None, s.CorrectionRequest)
_stub("POST", "/messages/{id}/escalate", None, s.ReasonRequest)

# Needs approval
_stub("GET", "/review-items/count", s.PendingCount)
_stub("GET", "/review-items/{id}", s.ReviewItemDetail)
_stub("POST", "/review-items/{id}/approve", None, s.ApproveRequest)
_stub("POST", "/review-items/{id}/reject", None, s.RejectRequest)
_stub("POST", "/review-items/{id}/assign", None, s.AssignRequest)

# Spam
_stub("GET", "/spam/stats", s.SpamStats)
_stub("POST", "/spam/{id}/release")
_stub("POST", "/spam/{id}/block-sender", None, s.BlockSenderRequest)

# Chats
_stub("GET", "/conversations/stats", s.ConversationStats)
_stub("GET", "/conversations/{id}", s.ConversationDetail)
_stub("POST", "/conversations/{id}/takeover")
_stub("POST", "/conversations/{id}/messages", None, s.ChatReplyRequest)
_stub("POST", "/conversations/{id}/release")
_stub("POST", "/conversations/{id}/resolve")

# Audit
_stub("GET", "/traces/{trace_id}", s.Trace)

# Knowledge
_stub("GET", "/kb/documents", s.Page[s.KbDocument])
_stub("POST", "/kb/documents/link", s.KbDocument, s.AddLinkRequest)
_stub("POST", "/kb/documents/{id}/approve")
_stub("POST", "/kb/documents/{id}/retire")
_stub("POST", "/kb/test-query", s.TestQueryResponse, s.TestQueryRequest)

# Connectors
_stub("GET", "/connectors/catalog", s.Page[s.CatalogEntry])
_stub("GET", "/channel-accounts", s.Page[s.ChannelAccount])
_stub("POST", "/channel-accounts", s.ChannelAccount, s.NewChannelAccount)
_stub("POST", "/channel-accounts/{id}/test", s.ConnectorTest)
_stub("DELETE", "/channel-accounts/{id}")
_stub("POST", "/channel-accounts/{id}/api-key", s.ApiKey)
_stub("GET", "/customer-sources", s.Page[s.CustomerSource])
_stub("POST", "/customer-sources", s.CustomerSource, s.NewCustomerSource)
_stub("POST", "/customer-sources/test", s.ConnectorTest, s.NewCustomerSource)
_stub("DELETE", "/customer-sources/{id}")

# Settings
_stub("GET", "/settings/kill-switch", s.KillSwitch)
_stub("PUT", "/settings/kill-switch", s.KillSwitch, s.KillSwitch)
_stub("GET", "/policies/current", s.Policy)
_stub("POST", "/policies/proposals", s.ProposalResult, s.NewPolicyProposal)
_stub("POST", "/policies/proposals/{id}/approve")
_stub("GET", "/users", s.Page[s.User])
_stub("POST", "/users/invite", s.User, s.InviteRequest)
_stub("PATCH", "/users/{id}", s.User, s.UserPatch)
_stub("DELETE", "/users/{id}")
_stub("GET", "/settings/data", s.DataSettings)
_stub("PUT", "/settings/data", s.DataSettings, s.DataSettingsPatch)
