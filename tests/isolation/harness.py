"""Reusable tenant-isolation checks.

Sign in as tenant A, call every endpoint with tenant B's identifiers, and report any call that
answers with data instead of 404/403. Endpoints are read from the app's OpenAPI schema, so a new
endpoint is covered automatically: it counts as tenant-scoped unless it is listed in PUBLIC.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi import FastAPI

# Endpoints that work without a session, so there is no tenant to isolate. Adding to this list is
# a security decision: say why in the pull request.
PUBLIC: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/healthz"),
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/mfa/verify"),
        ("POST", "/api/v1/auth/password/forgot"),
        ("GET", "/api/v1/auth/providers"),
        ("GET", "/api/v1/auth/google/start"),
        ("GET", "/api/v1/auth/google/callback"),
        # No session by design: another system posts mail, and its API key says which mailbox
        # (ADR-0005). A key only ever reaches its own tenant.
        ("POST", "/api/v1/messages"),
        # Google's Pub/Sub calls this with a signed token, not a session (ADR-0009). The token
        # says which service account sent it; the note only names a mailbox, and nothing comes
        # back except 204. An unknown or foreign mailbox gets the same answer.
        ("POST", "/hooks/gmail/pubsub"),
    }
)

# Each path parameter belongs to a kind of record: the path segment just before `{...}`.
# A new kind must be added here and to the tenancy fixture, or the coverage test fails.
RESOURCE_KINDS: frozenset[str] = frozenset(
    {
        "messages",
        "attachments",
        "review-items",
        "spam",
        "conversations",
        "traces",
        "documents",
        "channel-accounts",
        "customer-sources",
        "proposals",
        "users",
    }
)

Json = dict[str, Any]


@dataclass(frozen=True)
class Endpoint:
    method: str
    path: str
    path_params: tuple[str, ...]
    required_query: tuple[tuple[str, Json], ...]
    body: tuple[str, Json] | None  # (content type, schema)
    spec: Json = field(repr=False, compare=False, hash=False)

    @property
    def label(self) -> str:
        return f"{self.method} {self.path}"


@dataclass(frozen=True)
class Tenancy:
    """Two tenants. `client_a` is signed in as tenant A; every id and secret belongs to B."""

    client_a: httpx.Client
    ids_b: dict[str, str]  # resource kind -> an id that exists in tenant B
    b_values: frozenset[str]  # text that must never appear in a response to tenant A


def kind_of(path: str, param: str) -> str:
    match = re.search(r"/([^/]+)/\{" + re.escape(param) + r"\}", path)
    if match is None:
        raise ValueError(f"cannot tell what {{{param}}} refers to in {path}")
    return match.group(1)


def endpoints(app: FastAPI) -> list[Endpoint]:
    spec: Json = app.openapi()
    found: list[Endpoint] = []
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            parameters = [_resolve(spec, p) for p in operation.get("parameters", [])]
            body: tuple[str, Json] | None = None
            content = _resolve(spec, operation.get("requestBody", {})).get("content", {})
            for content_type, media in content.items():
                body = (content_type, media.get("schema", {}))
                break
            found.append(
                Endpoint(
                    method=method.upper(),
                    path=path,
                    path_params=tuple(p["name"] for p in parameters if p["in"] == "path"),
                    required_query=tuple(
                        (p["name"], p.get("schema", {}))
                        for p in parameters
                        if p["in"] == "query" and p.get("required")
                    ),
                    body=body,
                    spec=spec,
                )
            )
    return found


def scoped(app: FastAPI) -> list[Endpoint]:
    return [e for e in endpoints(app) if (e.method, e.path) not in PUBLIC]


def check(endpoint: Endpoint, tenancy: Tenancy) -> list[str]:
    """Return what is wrong with this endpoint's answer to tenant A; empty means isolated."""
    problems: list[str] = []
    url = endpoint.path
    for param in endpoint.path_params:
        kind = kind_of(endpoint.path, param)
        if kind not in tenancy.ids_b:
            return [f"no tenant-B id for {kind!r}; add it to the tenancy fixture"]
        url = url.replace("{" + param + "}", tenancy.ids_b[kind])

    params = {name: _sample(endpoint.spec, schema) for name, schema in endpoint.required_query}
    kwargs: dict[str, Any] = {"params": params}
    if endpoint.body is not None:
        content_type, schema = endpoint.body
        sample = _sample(endpoint.spec, schema)
        if content_type == "multipart/form-data":
            kwargs["files"] = {"file": ("probe.txt", b"probe", "text/plain")}
            kwargs["data"] = {k: v for k, v in sample.items() if k != "file"}
        else:
            kwargs["json"] = sample

    response = tenancy.client_a.request(endpoint.method, url, **kwargs)

    # 501 is a stub that is not built yet: it answers nothing, so it cannot leak. It stops being
    # accepted by itself the day the stub is replaced, because then it answers 200 or 404.
    if endpoint.path_params and response.status_code not in (403, 404, 501):
        problems.append(
            f"{endpoint.label} gave {response.status_code} for another tenant's id (want 403/404)"
        )
    if response.status_code >= 500 and response.status_code != 501:
        problems.append(f"{endpoint.label} crashed with {response.status_code}")
    leaked = sorted(v for v in tenancy.b_values if v in response.text)
    if leaked:
        problems.append(f"{endpoint.label} leaked tenant B data: {leaked}")
    return problems


def _resolve(spec: Json, node: Json) -> Json:
    while "$ref" in node:
        target: Any = spec
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        node = target
    return node


def _sample(spec: Json, schema: Json) -> Any:
    """A minimal value that passes validation, so the request reaches the tenant check."""
    schema = _resolve(spec, schema)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [o for o in schema[key] if o.get("type") != "null"]
            return _sample(spec, options[0])
    kind = schema.get("type")
    if kind == "object":
        required = set(schema.get("required", []))
        props: Json = schema.get("properties", {})
        extra = schema.get("additionalProperties")
        if not props and isinstance(extra, dict):
            return {"key": _sample(spec, extra)}
        return {n: _sample(spec, s) for n, s in props.items() if n in required}
    if kind == "array":
        return [_sample(spec, schema.get("items", {}))]
    if kind == "integer":
        return schema.get("minimum", 1)
    if kind == "number":
        return schema.get("minimum", 1.0)
    if kind == "boolean":
        return False
    fmt = schema.get("format")
    if fmt == "date-time":
        return "2026-01-01T00:00:00Z"
    if fmt == "date":
        return "2026-01-01"
    return "probe"
