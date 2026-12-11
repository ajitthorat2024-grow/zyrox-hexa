"""M4.4c leftovers: a look-alike such as `notexample.com` is not a reserved domain (no database)."""

import re

import pytest

from scripts.run_gates import SAFE_DOMAIN as GATES_SAFE_DOMAIN
from tests.unit.test_no_real_mail_or_send_paths import SAFE_DOMAIN as GUARD_SAFE_DOMAIN

BOTH: list[tuple[str, re.Pattern[str]]] = [
    ("run_gates", GATES_SAFE_DOMAIN),
    ("mail_guard_test", GUARD_SAFE_DOMAIN),
]


@pytest.mark.parametrize(("name", "pattern"), BOTH)
@pytest.mark.parametrize(
    "domain", ["notexample.com", "myexample.org", "realexample.net", "gmail.com"]
)
def test_a_look_alike_of_a_reserved_domain_is_not_safe(
    name: str, pattern: re.Pattern[str], domain: str
) -> None:
    assert pattern.search(domain) is None, f"{name} accepts {domain}"


@pytest.mark.parametrize(("name", "pattern"), BOTH)
@pytest.mark.parametrize(
    "domain",
    ["mail.example.com", "example.com", "example.org", "x.test", "a.b.example", "host.invalid"],
)
def test_reserved_domains_and_their_subdomains_are_still_safe(
    name: str, pattern: re.Pattern[str], domain: str
) -> None:
    assert pattern.search(domain) is not None, f"{name} rejects {domain}"
