"""PR 2 (.claude/reports/remaining-work-plan.md): shapes and ranges of the settings bodies.

Spec: docs/03-api-contract.md (settings/kill-switch, settings/data), decisions-log 20 Dec:
retention_days 7..90 (default 90), max_auto_replies_per_hour 0..2000 (default 600), region and
kms_key_alias are read-only. The bodies are plain whole numbers, never decimals or text.
"""

import pytest
from pydantic import ValidationError

from apps.api import schemas as s


def patch(retention: object = 90, cap: object = 600) -> s.DataSettingsPatch:
    return s.DataSettingsPatch.model_validate(
        {"retention_days": retention, "max_auto_replies_per_hour": cap}
    )


@pytest.mark.parametrize("days", [7, 8, 30, 89, 90])
def test_retention_inside_the_range_is_accepted(days: int) -> None:
    assert patch(retention=days).retention_days == days


@pytest.mark.parametrize("days", [-1, 0, 1, 6, 91, 180, 365, 10_000])
def test_retention_outside_7_to_90_is_refused(days: int) -> None:
    with pytest.raises(ValidationError):
        patch(retention=days)


@pytest.mark.parametrize("cap", [0, 1, 600, 1999, 2000])
def test_a_send_cap_inside_the_range_is_accepted(cap: int) -> None:
    assert patch(cap=cap).max_auto_replies_per_hour == cap


@pytest.mark.parametrize("cap", [-1, 2001, 100_000])
def test_a_send_cap_outside_0_to_2000_is_refused(cap: int) -> None:
    with pytest.raises(ValidationError):
        patch(cap=cap)


@pytest.mark.parametrize("bad", ["ninety", None, 90.5, True, [90]])
def test_retention_must_be_a_whole_number(bad: object) -> None:
    with pytest.raises(ValidationError):
        patch(retention=bad)


@pytest.mark.parametrize("bad", ["many", None, 10.5, False, [1]])
def test_the_send_cap_must_be_a_whole_number(bad: object) -> None:
    with pytest.raises(ValidationError):
        patch(cap=bad)


def test_both_fields_are_required() -> None:
    with pytest.raises(ValidationError):
        s.DataSettingsPatch.model_validate({"retention_days": 90})
    with pytest.raises(ValidationError):
        s.DataSettingsPatch.model_validate({"max_auto_replies_per_hour": 600})


def test_the_data_response_carries_the_two_numbers_and_the_two_read_only_fields() -> None:
    shown = s.DataSettings(
        retention_days=90,
        max_auto_replies_per_hour=600,
        region="ap-south-1",
        kms_key_alias="alias/example",
    ).model_dump()
    assert set(shown) == {"retention_days", "max_auto_replies_per_hour", "region", "kms_key_alias"}


def test_region_and_key_alias_cannot_be_set_through_the_patch() -> None:
    body = s.DataSettingsPatch.model_validate(
        {
            "retention_days": 30,
            "max_auto_replies_per_hour": 10,
            "region": "us-east-1",
            "kms_key_alias": "alias/attacker",
        }
    )
    assert "region" not in body.model_dump()
    assert "kms_key_alias" not in body.model_dump()


def test_the_kill_switch_body_is_exactly_a_boolean_called_paused() -> None:
    assert s.KillSwitch(paused=True).model_dump() == {"paused": True}
    assert s.KillSwitch(paused=False).model_dump() == {"paused": False}
    with pytest.raises(ValidationError):
        s.KillSwitch.model_validate({})
    with pytest.raises(ValidationError):
        s.KillSwitch.model_validate({"paused": "maybe"})
