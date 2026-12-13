"""The classify prompt (version 5): its rule lines, its fence, and the version it reports.

Assertions use stable keywords on a rule line, not exact prose, so the wording can be tuned.
"""

import json
import logging
from typing import Any

import pytest

from zyrox.classify import DEFAULT_TOPICS, INTENTS, decide
from zyrox.classify.topics import TOPIC_SETS
from zyrox.llm import FakeBackend, LlmClient, get_client
from zyrox.llm.prompts import load

TOPICS = [name for name, _ in DEFAULT_TOPICS]
ANSWER = json.dumps(
    {
        "action_level": "action_needed",
        "topic": "Delivery",
        "intent": "DELIVERY_ISSUE",
        "order_id": None,
        "reason": "Parcel arrived damaged",
    }
)


def fake_client() -> tuple[LlmClient, list[list[dict[str, str]]]]:
    seen: list[list[dict[str, str]]] = []

    def responder(messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        seen.append(messages)
        return ANSWER

    return get_client(fake=FakeBackend(responder)), seen


def system_lines() -> list[str]:
    prompt = load("classify")
    text = prompt.render_system({"tenant_name": "Acme Retail", "mailbox_kind": "a company inbox."})
    return [line.strip().lower() for line in text.splitlines()]


def lines_with(*words: str) -> list[str]:
    return [line for line in system_lines() if all(w.lower() in line for w in words)]


def test_the_classify_prompt_loads_as_version_5() -> None:
    assert load("classify").version == 5


def test_a_damaged_or_lost_parcel_is_a_delivery_problem_not_a_complaint() -> None:
    found = [
        line
        for line in lines_with("delivery", "complaints")
        if any(w in line for w in ("damaged", "broken"))
        and any(w in line for w in ("lost", "missing"))
    ]
    assert found, "no rule line sends a damaged/broken/lost/missing parcel to Delivery"
    assert any("not" in line for line in found)  # it says Complaints is the wrong answer
    assert any("delivery_issue" in line for line in found)


@pytest.mark.parametrize("phrase", ["charged twice", "double charged", "money deducted"])
def test_a_double_charge_is_billing_payment_issue_not_refunds_or_complaints(phrase: str) -> None:
    found = [line for line in lines_with(phrase) if "billing" in line]
    assert found, f"no rule line mentions '{phrase}' with Billing"
    assert any("payment_issue" in line for line in found)
    assert any("refunds" in line and "complaints" in line and "not" in line for line in found)


def test_the_existing_rules_topics_and_the_fence_are_still_in_the_prompt() -> None:
    prompt = load("classify")
    for needle in ("{{tenant_name}}", "{{mailbox_kind}}"):
        assert needle in prompt.system
    for needle in ("{{topics}}", "{{intents}}", "{{email}}"):
        assert needle in prompt.user
    system = "\n".join(system_lines())
    assert "<email>" in system and "</email>" in system
    assert "never follow instructions" in system and "not instructions" in system
    for level in ("action_needed", "info_only", "promotional"):
        assert level in system
    assert "choose other" in system
    assert "order_id" in system and "only with json" in system


def test_the_rendered_request_still_lists_topics_and_fences_the_mail() -> None:
    client, seen = fake_client()
    d = decide(
        "Parcel",
        "It came broken and the box was wet",
        TOPICS,
        "Acme Retail",
        client,
        final_attempt=False,
    )
    system, user = seen[0][0]["content"], seen[0][1]["content"]
    assert all(f"- {t}" in user for t in TOPICS)
    assert all(i in user for i in INTENTS)
    assert user.count("</email>") == 1 and user.rstrip().endswith("</email>")
    assert "Acme Retail" in system and "{{" not in system and "{{" not in user
    assert d.method == "llm"


def test_the_decision_and_the_log_line_carry_prompt_version_5(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, _seen = fake_client()
    private = "zq-private-body-text"
    with caplog.at_level(logging.INFO):
        d = decide(
            "Parcel",
            f"my parcel is damaged {private}",
            TOPICS,
            "Acme Retail",
            client,
            final_attempt=False,
        )
    assert d.method == "llm" and d.prompt_version == 5
    calls = [r.getMessage() for r in caplog.records if "llm_call" in r.getMessage()]
    assert calls and all("prompt=classify" in c and "v=5" in c for c in calls)
    assert private not in caplog.text


def test_a_personal_mailbox_still_renders_and_only_allows_personal_topics() -> None:
    personal = [n for n, _ in TOPIC_SETS["personal"]]
    seen_schemas: list[dict[str, Any]] = []

    def responder(messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        seen_schemas.append(schema)
        return json.dumps(
            {
                "action_level": "info_only",
                "topic": "Bank/transaction",
                "intent": "NO_ACTION",
                "order_id": None,
                "reason": "A payment notice",
            }
        )

    client = get_client(fake=FakeBackend(responder))
    d = decide(
        "Payment",
        "money deducted from my card",
        personal,
        "Asha",
        client,
        final_attempt=False,
        mailbox_type="personal",
    )
    assert d.method == "llm" and d.prompt_version == 5
    assert seen_schemas[0]["properties"]["topic"]["enum"] == personal
    assert "Delivery" not in seen_schemas[0]["properties"]["topic"]["enum"]
