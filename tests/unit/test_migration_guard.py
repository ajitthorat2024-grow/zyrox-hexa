import pytest

from zyrox.common.migrations import downgrade_allowed


@pytest.mark.parametrize(
    "database", ["platform", "postgres", "platform_dev", "", None, "roundtrip"]
)
def test_a_real_database_is_never_downgraded_by_accident(database: str | None) -> None:
    assert downgrade_allowed(database, {}) is False


@pytest.mark.parametrize("database", ["roundtrip_ab12cd34ef", "guardtest_1"])
def test_a_throwaway_database_may_be_downgraded(database: str) -> None:
    assert downgrade_allowed(database, {}) is True


def test_it_can_be_allowed_on_purpose_and_only_with_exactly_one() -> None:
    assert downgrade_allowed("platform", {"ALLOW_DOWNGRADE": "1"}) is True
    for not_quite in ("0", "true", "yes", ""):
        assert downgrade_allowed("platform", {"ALLOW_DOWNGRADE": not_quite}) is False
