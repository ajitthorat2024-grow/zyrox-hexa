"""The isolation harness itself: it covers every endpoint and it catches a leak."""

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from apps.api.main import app
from tests.isolation import harness
from tests.isolation.harness import PUBLIC, RESOURCE_KINDS, Tenancy, endpoints, kind_of, scoped


def test_every_path_parameter_refers_to_a_known_kind_of_record() -> None:
    unknown = {
        f"{e.label} {{{p}}}: {kind_of(e.path, p)}"
        for e in endpoints(app)
        for p in e.path_params
        if kind_of(e.path, p) not in RESOURCE_KINDS
    }
    assert not unknown, f"add these kinds to RESOURCE_KINDS and the tenancy fixture: {unknown}"


def test_public_list_has_no_stale_entries() -> None:
    existing = {(e.method, e.path) for e in endpoints(app)}
    assert existing >= PUBLIC, f"not in the API any more: {PUBLIC - existing}"


def test_everything_not_public_is_checked() -> None:
    all_count = len(endpoints(app))
    assert len(scoped(app)) == all_count - len(PUBLIC)
    assert len(scoped(app)) > 40


# --- A toy API, to prove the harness can tell isolated from leaky ----------------------------

TENANT_B = "tenant-b"
DATA = {"tenant-a": {"a-1": "alpha"}, TENANT_B: {"b-1": "SECRET-B"}}


class Rename(BaseModel):
    name: str


def toy_app(*, leaky: bool) -> FastAPI:
    toy = FastAPI()

    def who(x_tenant: str | None) -> str:
        if x_tenant not in DATA:
            raise HTTPException(401)
        return x_tenant

    @toy.get("/items")
    def list_items(x_tenant: str | None = Header(default=None)) -> list[str]:
        tenants = DATA if leaky else {who(x_tenant): DATA[who(x_tenant)]}
        return [v for items in tenants.values() for v in items.values()]

    @toy.get("/items/{id}")
    def get_item(id: str, x_tenant: str | None = Header(default=None)) -> str:
        for tenant, items in DATA.items():
            if id in items and (leaky or tenant == who(x_tenant)):
                return items[id]
        raise HTTPException(404)

    @toy.post("/items/{id}/rename")
    def rename(id: str, body: Rename, x_tenant: str | None = Header(default=None)) -> str:
        for tenant, items in DATA.items():
            if id in items and (leaky or tenant == who(x_tenant)):
                items[id] = body.name
                return "ok"
        raise HTTPException(404)

    return toy


def run_toy(*, leaky: bool) -> list[str]:
    toy = toy_app(leaky=leaky)
    client: httpx.Client = TestClient(toy, headers={"x-tenant": "tenant-a"})
    tenancy = Tenancy(client, {"items": "b-1"}, frozenset({"b-1", "SECRET-B"}))
    problems: list[str] = []
    for endpoint in endpoints(toy):
        problems += harness.check(endpoint, tenancy)
    return problems


def test_harness_passes_an_isolated_api() -> None:
    assert run_toy(leaky=False) == []
    assert DATA[TENANT_B]["b-1"] == "SECRET-B"  # and nothing was changed on the way


def test_harness_catches_a_leaking_api() -> None:
    problems = run_toy(leaky=True)
    assert any("GET /items/{id}" in p for p in problems)
    assert any("GET /items " in p or "GET /items leaked" in p for p in problems)
    assert any("POST /items/{id}/rename" in p for p in problems)
    DATA[TENANT_B]["b-1"] = "SECRET-B"  # the leaky rename overwrote it; put it back
