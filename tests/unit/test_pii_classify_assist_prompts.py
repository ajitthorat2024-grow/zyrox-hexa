"""RED-AUDIT PR c: what `decide` (classify) and `write_notes` (assist) hand to the model.

Interface assumed:
- `decide(..., known_names: Sequence[str] = ())` (keyword only, new): names that are hidden
  wherever they appear in the mail text, whatever the case. The job handler passes the sender
  display name (`inbound_messages.from_name`) and the matched customer name when it has one.
- `write_notes(subject, body, llm, today, stats=None)` keeps its signature; it hides names by cue.
- `Decision.reason` may be masked in `decide` or just before the insert; these tests only look at
  what the model receives (the stored reason is tested against the database).
"""

import json
from datetime import date
from typing import Any

from tests.pii_helpers import (
    CROSS_SECTION,
    KNOWN_NAME_SAMPLES,
    all_values,
    leaks,
    text_of,
    values_of,
)
from zyrox.classify import DEFAULT_TOPICS, decide
from zyrox.classify.assist import write_notes
from zyrox.llm import FakeBackend, LlmClient, fence, get_client

TOPICS = [name for name, _ in DEFAULT_TOPICS]
CLASSIFY_ANSWER = json.dumps(
    {
        "action_level": "info_only",
        "topic": "Other",
        "intent": "OTHER",
        "order_id": None,
        "reason": "No action",
    }
)
ASSIST_ANSWER = json.dumps(
    {"summary": "a\nb", "why_it_matters": "w", "due_date": None, "draft_reply": "ok"}
)


def spy(answer: str) -> tuple[LlmClient, list[list[dict[str, str]]]]:
    seen: list[list[dict[str, str]]] = []

    def responder(messages: list[dict[str, str]], _schema: dict[str, Any]) -> str:
        seen.append(messages)
        return answer

    return get_client(fake=FakeBackend(responder)), seen


def joined(seen: list[list[dict[str, str]]]) -> str:
    return "\n".join(m["content"] for call in seen for m in call)


def tainted_body(ids: list[str] | None = None) -> str:
    return "\n".join(text_of(i) for i in (ids or CROSS_SECTION))


def test_the_classify_prompt_holds_no_raw_personal_data_in_a_personal_mailbox() -> None:
    client, seen = spy(CLASSIFY_ANSWER)
    decide(
        "Mail asha.demo@mail.example.test",
        tainted_body(),
        TOPICS,
        "Acme",
        client,
        mailbox_type="personal",
    )
    assert seen, "the model must have been called"
    assert leaks(joined(seen)) == []


def test_the_classify_prompt_holds_no_raw_personal_data_in_a_company_mailbox() -> None:
    # name-myname-01 mentions an order cancel, which a rule settles without the model.
    ids = [i for i in CROSS_SECTION if i not in ("name-myname-01",)]
    client, seen = spy(CLASSIFY_ANSWER)
    decide("Hello", tainted_body(ids), TOPICS, "Acme", client, mailbox_type="company")
    assert seen, "the model must have been called"
    assert leaks(joined(seen), all_values(ids)) == []


def test_names_become_a_name_token_in_the_classify_prompt() -> None:
    client, seen = spy(CLASSIFY_ANSWER)
    decide("Hi", text_of("name-greeting-01"), TOPICS, "Acme", client, mailbox_type="personal")
    out = joined(seen)
    assert "[NAME]" in out and "Asha Verma" not in out
    assert "Dear" in out  # the cue word stays: intent is not lost


def test_a_sender_display_name_passed_as_known_names_is_hidden_anywhere() -> None:
    client, seen = spy(CLASSIFY_ANSWER)
    body = "The parcel for Leela Menon is damaged. Please check with leela menon again."
    decide(
        "Parcel", body, TOPICS, "Acme", client, mailbox_type="personal", known_names=["Leela Menon"]
    )
    out = joined(seen)
    assert "Leela Menon" not in out and "leela menon" not in out and "[NAME]" in out


def test_a_matched_customer_name_is_hidden_as_well() -> None:
    client, seen = spy(CLASSIFY_ANSWER)
    decide(
        "Statement",
        text_of("name-known-customer-01"),
        TOPICS,
        "Acme",
        client,
        mailbox_type="personal",
        known_names=["Rajiv Pillai", "Leela Menon"],
    )
    assert leaks(joined(seen), values_of("name-known-customer-01")) == []
    assert "statement" in joined(seen).lower()  # the request itself survives


def test_without_known_names_decide_still_works_and_hides_what_it_can() -> None:
    client, seen = spy(CLASSIFY_ANSWER)
    d = decide(
        "Hi", text_of("name-known-sender-01"), TOPICS, "Acme", client, mailbox_type="personal"
    )
    assert d.topic == "Other" and seen
    assert KNOWN_NAME_SAMPLES  # (no cue in this text: it is only caught with known_names)


def test_clean_mail_reaches_the_model_byte_for_byte_as_before() -> None:
    subject, body = "Question", "Hello, order 4410 cost Rs 1,29,900 and is due on 2026-12-20."
    client, seen = spy(CLASSIFY_ANSWER)
    decide(subject, body, TOPICS, "Acme", client, mailbox_type="personal")
    assert fence(f"{subject}\n{body}") in seen[0][1]["content"]


def test_clean_hinglish_and_devanagari_mail_is_not_changed() -> None:
    body = "Mera order 4410 abhi tak nahi aaya. मेरा ऑर्डर 4410 अभी नहीं आया।"
    client, seen = spy(CLASSIFY_ANSWER)
    decide("Order", body, TOPICS, "Acme", client, mailbox_type="personal")
    assert fence(f"Order\n{body}") in seen[0][1]["content"]


# ---- assist ---------------------------------------------------------------------------------


def test_the_assist_prompt_holds_no_raw_personal_data() -> None:
    client, seen = spy(ASSIST_ANSWER)
    write_notes("Mail asha.demo@mail.example.test", tainted_body(), client, date(2026, 12, 14))
    assert seen, "the model must have been called"
    assert leaks(joined(seen)) == []


def test_assist_names_are_a_name_token_so_a_draft_may_greet_name() -> None:
    client, seen = spy(ASSIST_ANSWER)
    write_notes("Hi", text_of("name-signature-01"), client, date(2026, 12, 14))
    out = joined(seen)
    assert "[NAME]" in out and "Priya Nair" not in out


def test_the_assist_prompt_keeps_clean_text_byte_for_byte() -> None:
    body = "Please pay the bill of Rs 1,200 by 2026-12-20. Order 4410."
    client, seen = spy(ASSIST_ANSWER)
    write_notes("Bill", body, client, date(2026, 12, 14))
    assert fence(f"Bill\n{body}") in seen[0][1]["content"]
