"""Tenant A must never read or change tenant B's records, whichever endpoint it tries."""

import pytest

from apps.api.main import app
from tests.isolation.harness import Endpoint, Tenancy, check, scoped


@pytest.mark.parametrize("endpoint", scoped(app), ids=lambda e: e.label)
def test_endpoint_does_not_expose_another_tenant(endpoint: Endpoint, tenancy: Tenancy) -> None:
    assert check(endpoint, tenancy) == []
