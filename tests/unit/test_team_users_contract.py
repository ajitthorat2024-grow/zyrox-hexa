"""PR D1: contract and permission invariants for `GET /users` (no database).

Spec: docs/03-api-contract.md (`GET /users [A,S]`), `team:read` = admin and supervisor (plan D1-b),
`apps/api/schemas.py::User` is `{id, name, email, role}`.
"""

import pytest
from pydantic import ValidationError

from apps.api import schemas as s
from zyrox.auth.permissions import PERMISSIONS as ROLE_PERMISSIONS

FORBIDDEN_FIELDS = {
    "password_hash",
    "mfa_secret_enc",
    "mfa_enabled",
    "mfa_last_step",
    "google_sub",
    "status",
    "failed_logins",
    "locked_until",
    "last_login_at",
    "tenant_id",
}


def test_the_user_schema_is_exactly_id_name_email_role() -> None:
    assert set(s.User.model_fields) == {"id", "name", "email", "role"}
    assert not FORBIDDEN_FIELDS & set(s.User.model_fields)


def test_only_admin_and_supervisor_have_team_read() -> None:
    allowed = {role for role, perms in ROLE_PERMISSIONS.items() if "team:read" in perms}
    assert allowed == {"admin", "supervisor"}


def test_only_admin_has_ai_read() -> None:
    allowed = {role for role, perms in ROLE_PERMISSIONS.items() if "ai:read" in perms}
    assert allowed == {"admin"}


def test_the_catalog_entry_schema_matches_the_contract() -> None:
    assert set(s.CatalogEntry.model_fields) == {"type", "group", "name", "description", "status"}


# ---- PR 3a: invite, change role, remove (plan-pr3-users-admin.md) ----


def test_only_admin_has_team_manage() -> None:
    allowed = {role for role, perms in ROLE_PERMISSIONS.items() if "team:manage" in perms}
    assert allowed == {"admin"}


def test_team_read_is_unchanged_by_team_manage() -> None:
    allowed = {role for role, perms in ROLE_PERMISSIONS.items() if "team:read" in perms}
    assert allowed == {"admin", "supervisor"}


def test_the_invite_result_is_user_link_and_expiry() -> None:
    assert set(s.InviteResult.model_fields) == {"user", "invite_link", "expires_at"}
    assert not FORBIDDEN_FIELDS & set(s.InviteResult.model_fields)


def test_the_invite_request_is_name_email_role() -> None:
    assert set(s.InviteRequest.model_fields) == {"name", "email", "role"}


def test_the_role_patch_holds_only_the_role() -> None:
    assert set(s.UserPatch.model_fields) == {"role"}


def test_the_invite_request_rejects_bad_input() -> None:
    good = {"name": "Invented Person", "email": "a@example.test", "role": "agent"}
    s.InviteRequest.model_validate(good)
    for bad in (
        {**good, "name": ""},
        {**good, "name": "x" * 101},
        {**good, "email": "nope"},
        {**good, "role": "owner"},
    ):
        with pytest.raises(ValidationError):
            s.InviteRequest.model_validate(bad)
