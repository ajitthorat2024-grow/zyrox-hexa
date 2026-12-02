"""Fixtures for the tenant-isolation tests."""

import pytest

from tests.isolation.harness import Tenancy


@pytest.fixture
def tenancy() -> Tenancy:
    """Two tenants with data, and a client signed in as tenant A.

    This is the one piece that waits for M1 (database, tenants, sign-in). When it exists, create
    tenants A and B, put at least one record of every kind in RESOURCE_KINDS into B, sign in as
    a user of A, and return the Tenancy. Nothing else in the isolation tests needs to change.
    """
    pytest.skip("waiting for M1: there are no tenants, database or sign-in to test against yet")
