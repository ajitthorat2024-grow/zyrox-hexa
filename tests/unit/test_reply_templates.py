"""M5.2b-1: the three approved reply templates, their loader, lint and renderer (ADR-0026).

Invented values only (reserved example data). Nothing here reads mail.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from zyrox.compose.templates import (
    Template,
    TemplateNotApproved,
    lint_template,
    load_template,
    render,
    skeleton,
)
from zyrox.guardrails.grounding import Allowed, grounding_check

IDS = ["refund_approved", "refund_processing", "delivery_status"]
REPLIES_DIR = Path(__file__).resolve().parents[2] / "prompts" / "replies"

# Invented, demo-shaped values.
NAME = "Asha Rao"
REFUND_ID = "RF-000123"
AMOUNT = "₹2,450.00"
ORDER_ID = "ZR-2026-001005"

BODIES = {
    "refund_approved": [
        "Hello {{customer_name}},",
        "",
        "Thank you for your message. Your refund {{refund_id}} for {{refund_amount}} is approved.",
        "",
        "Kind regards,",
        "Support team",
    ],
    "refund_processing": [
        "Hello {{customer_name}},",
        "",
        "Thank you for your message. Your refund {{refund_id}} for {{refund_amount}} is being"
        " processed.",
        "",
        "Kind regards,",
        "Support team",
    ],
    "delivery_status": [
        "Hello {{customer_name}},",
        "",
        "Thank you for your message. The status of your order {{order_id}} is {{order_status}}.",
        "",
        "Kind regards,",
        "Support team",
    ],
}
VALUES = {
    "refund_approved": {"customer_name": NAME, "refund_id": REFUND_ID, "refund_amount": AMOUNT},
    "refund_processing": {"customer_name": NAME, "refund_id": REFUND_ID, "refund_amount": AMOUNT},
    "delivery_status": {
        "customer_name": "Ravi Menon",
        "order_id": ORDER_ID,
        "order_status": "shipped",
    },
}
ALLOWED = {
    "refund_approved": Allowed(
        amounts={Decimal("2450.00")}, ids={REFUND_ID}, names={NAME}, currency="INR"
    ),
    "refund_processing": Allowed(
        amounts={Decimal("2450.00")}, ids={REFUND_ID}, names={NAME}, currency="INR"
    ),
    "delivery_status": Allowed(ids={ORDER_ID}, names={"Ravi Menon"}),
}


def shipped(template_id: str) -> Template:
    return load_template(template_id)


def with_body(template_id: str, body: str, **changes: object) -> Template:
    return shipped(template_id).model_copy(update={"body": body, **changes})


def write_yaml(
    tmp_path: Path,
    approved_by: str | None = "Ajit",
    approved_on: str | None = "2026-12-14",
    template_id: str = "tmpl",
    extra: str = "",
) -> Path:
    lines = [f"id: {template_id}", "version: 1", "intent: REFUND_STATUS"]
    if approved_by is not None:
        lines.append(f'approved_by: "{approved_by}"')
    if approved_on is not None:
        lines.append(f'approved_on: "{approved_on}"' if approved_on != "null" else "approved_on:")
    lines += ["slots: [customer_name]", "body: |", "  Hello {{customer_name}},", ""]
    (tmp_path / "tmpl.yaml").write_text("\n".join(lines) + extra, encoding="utf-8")
    return tmp_path


# ---- the shipped files -------------------------------------------------------------------


@pytest.mark.parametrize("template_id", IDS)
def test_each_shipped_template_loads_and_is_approved_by_ajit_on_the_decision_date(
    template_id: str,
) -> None:
    t = shipped(template_id)
    assert t.id == template_id
    assert t.version == 1
    assert t.approved_by == "Ajit"
    assert t.approved_on == date(2026, 12, 14)


def test_the_three_files_exist_in_prompts_replies() -> None:
    for template_id in IDS:
        assert (REPLIES_DIR / f"{template_id}.yaml").is_file()


@pytest.mark.parametrize("template_id", IDS)
def test_the_wording_is_exactly_what_was_approved(template_id: str) -> None:
    assert shipped(template_id).body.strip().splitlines() == BODIES[template_id]


def test_refund_templates_answer_refund_status_and_delivery_answers_order_status() -> None:
    assert shipped("refund_approved").intent == "REFUND_STATUS"
    assert shipped("refund_processing").intent == "REFUND_STATUS"
    assert shipped("delivery_status").intent == "ORDER_STATUS"


def test_slot_lists_match_the_approved_slots() -> None:
    assert set(shipped("refund_approved").slots) == {"customer_name", "refund_id", "refund_amount"}
    assert set(shipped("refund_processing").slots) == {
        "customer_name",
        "refund_id",
        "refund_amount",
    }
    assert set(shipped("delivery_status").slots) == {"customer_name", "order_id", "order_status"}


def test_refund_templates_mention_neither_a_date_nor_an_expected_time() -> None:
    for template_id in ("refund_approved", "refund_processing"):
        body = shipped(template_id).body.lower()
        assert "expected" not in body
        assert "date" not in body
    assert "approved" in shipped("refund_approved").body
    assert "being processed" in shipped("refund_processing").body


def test_delivery_status_words_are_placed_shipped_delivered_and_nothing_else() -> None:
    words = shipped("delivery_status").status_words
    assert words == {"placed": "placed", "shipped": "shipped", "delivered": "delivered"}
    assert "cancelled" not in words


def test_refund_templates_have_no_status_words() -> None:
    assert shipped("refund_approved").status_words == {}


@pytest.mark.parametrize("template_id", IDS)
def test_each_file_records_where_the_approval_came_from(template_id: str) -> None:
    text = (REPLIES_DIR / f"{template_id}.yaml").read_text(encoding="utf-8")
    assert "decisions-log" in text


@pytest.mark.parametrize("template_id", IDS)
def test_the_shipped_templates_pass_the_lint(template_id: str) -> None:
    assert lint_template(shipped(template_id)) == []


# ---- the loader --------------------------------------------------------------------------


def test_a_valid_file_in_another_directory_loads(tmp_path: Path) -> None:
    t = load_template("tmpl", write_yaml(tmp_path))
    assert (t.id, t.approved_by, t.approved_on) == ("tmpl", "Ajit", date(2026, 12, 14))


@pytest.mark.parametrize("approved_by", ["", "   ", None])
def test_a_template_without_an_approver_is_not_loaded(
    tmp_path: Path, approved_by: str | None
) -> None:
    with pytest.raises(TemplateNotApproved):
        load_template("tmpl", write_yaml(tmp_path, approved_by=approved_by))


@pytest.mark.parametrize("approved_on", ["", "null", None])
def test_a_template_without_an_approval_date_is_not_loaded(
    tmp_path: Path, approved_on: str | None
) -> None:
    with pytest.raises(TemplateNotApproved):
        load_template("tmpl", write_yaml(tmp_path, approved_on=approved_on))


def test_a_malformed_file_is_refused(tmp_path: Path) -> None:
    folder = write_yaml(tmp_path, extra="surprise: 1\n")
    with pytest.raises(ValueError, match=r"(?s).+"):
        load_template("tmpl", folder)


def test_the_id_must_equal_the_file_name(tmp_path: Path) -> None:
    folder = write_yaml(tmp_path, template_id="other")
    with pytest.raises(ValueError, match=r"(?s).+"):
        load_template("tmpl", folder)


def test_the_loaded_template_cannot_be_changed() -> None:
    with pytest.raises(ValueError, match=r"(?s).+"):
        shipped("refund_approved").body = "changed"  # type: ignore[misc]


# ---- the lint ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "Hello {{customer_name}},\n\nYour refund {{refund_id}} for {{refund_amount}} is 5 old.\n",
        "Hello {{customer_name}},\n\nYour refund {{refund_id}} for {{refund_amount}} is ₹5.\n",
        "Hello {{customer_name}},\n\nYour refund {{refund_id}} for {{refund_amount}} is $5.\n",
        "Hello {{customer_name}},\n\nYour refund {{refund_id}} for {{refund_amount}} is €x.\n",
        "Hello {{customer_name}},\n\nYour refund {{refund_id}} for {{refund_amount}} is £x.\n",
    ],
)
def test_lint_rejects_literal_digits_and_currency_signs(bad: str) -> None:
    assert lint_template(with_body("refund_approved", bad)) != []


def test_lint_rejects_a_slot_that_is_used_but_not_declared() -> None:
    t = shipped("refund_approved")
    short = t.model_copy(update={"slots": ["customer_name", "refund_id"]})
    assert lint_template(short) != []


def test_lint_rejects_a_slot_that_is_declared_but_not_used() -> None:
    t = shipped("refund_approved")
    extra = t.model_copy(update={"slots": [*t.slots, "order_id"]})
    assert lint_template(extra) != []


@pytest.mark.parametrize(
    "greeting",
    [
        "Hi {{customer_name}},",
        "Dear {{customer_name}},",
        "Hello there {{customer_name}},",
        "Hello {{customer_name}}!",
        "Hello  {{customer_name}},",
        "Good day,",
    ],
)
def test_lint_requires_the_exact_greeting(greeting: str) -> None:
    body = shipped("refund_approved").body.replace("Hello {{customer_name}},", greeting)
    assert lint_template(with_body("refund_approved", body)) != []


def test_lint_rejects_a_lowercase_word_after_hello() -> None:
    body = shipped("refund_approved").body.replace(
        "Hello {{customer_name}},", "Hello dear {{customer_name}},"
    )
    assert lint_template(with_body("refund_approved", body)) != []


@pytest.mark.parametrize("sign_off", ["Customer Support", "Support Team", "Kind Regards,"])
def test_lint_rejects_two_capitalised_words_in_a_row(sign_off: str) -> None:
    body = shipped("refund_approved").body.replace("Support team", sign_off)
    if sign_off == "Kind Regards,":
        body = shipped("refund_approved").body.replace("Kind regards,", sign_off)
    assert lint_template(with_body("refund_approved", body)) != []


def test_lint_rejects_a_slot_name_that_is_not_on_the_list() -> None:
    body = shipped("refund_approved").body.replace("{{refund_id}}", "{{customer_email}}")
    t = with_body(
        "refund_approved", body, slots=["customer_name", "customer_email", "refund_amount"]
    )
    assert lint_template(t) != []


def test_lint_rejects_status_words_that_are_not_single_lowercase_words() -> None:
    t = shipped("delivery_status")
    for bad in ({"placed": "Placed"}, {"placed": "on its way"}, {"placed": "in2"}):
        assert lint_template(t.model_copy(update={"status_words": bad})) != []


def test_lint_messages_never_echo_the_template_text() -> None:
    body = shipped("refund_approved").body.replace("is approved", "is Zorblat9917 approved")
    messages = lint_template(with_body("refund_approved", body))
    assert messages != []
    assert "Zorblat9917" not in " ".join(messages)
    assert "9917" not in " ".join(messages)


# ---- render and skeleton -----------------------------------------------------------------


@pytest.mark.parametrize("template_id", IDS)
def test_render_fills_every_slot_and_leaves_no_token(template_id: str) -> None:
    text = render(shipped(template_id), VALUES[template_id])
    assert "{{" not in text and "}}" not in text
    for value in VALUES[template_id].values():
        assert value in text


def test_render_gives_the_approved_sentence() -> None:
    text = render(shipped("refund_approved"), VALUES["refund_approved"])
    assert text.strip().splitlines() == [
        "Hello Asha Rao,",
        "",
        "Thank you for your message. Your refund RF-000123 for ₹2,450.00 is approved.",
        "",
        "Kind regards,",
        "Support team",
    ]


def test_render_refuses_a_missing_slot() -> None:
    values = dict(VALUES["refund_approved"])
    del values["refund_id"]
    with pytest.raises((KeyError, ValueError)):
        render(shipped("refund_approved"), values)


def test_render_refuses_an_extra_slot() -> None:
    values = {**VALUES["refund_approved"], "customer_email": "asha.rao@mail-1.example"}
    with pytest.raises((KeyError, ValueError)):
        render(shipped("refund_approved"), values)


def test_the_order_status_must_come_from_the_fixed_word_list() -> None:
    for raw in ("Out For Delivery", "cancelled", "SHIPPED", "shipped!", ""):
        values = {**VALUES["delivery_status"], "order_status": raw}
        with pytest.raises((KeyError, ValueError)):
            render(shipped("delivery_status"), values)


@pytest.mark.parametrize("word", ["placed", "shipped", "delivered"])
def test_each_approved_status_word_renders(word: str) -> None:
    values = {**VALUES["delivery_status"], "order_status": word}
    assert f"is {word}." in render(shipped("delivery_status"), values)


@pytest.mark.parametrize("template_id", IDS)
def test_the_skeleton_is_the_body_with_tokens_kept(template_id: str) -> None:
    t = shipped(template_id)
    assert skeleton(t) == t.body
    for slot in t.slots:
        assert "{{" + slot + "}}" in skeleton(t)


# ---- grounding on the rendered text (M5.2a) ----------------------------------------------


@pytest.mark.parametrize("template_id", IDS)
def test_a_filled_template_passes_the_grounding_check(template_id: str) -> None:
    text = render(shipped(template_id), VALUES[template_id])
    result = grounding_check(text, ALLOWED[template_id])
    assert result.passed, [f.kind for f in result.unknown]


@pytest.mark.parametrize("template_id", IDS)
def test_the_unfilled_skeleton_passes_with_nothing_allowed(template_id: str) -> None:
    assert grounding_check(skeleton(shipped(template_id)), Allowed()).passed


def test_a_rendered_text_with_one_invented_fact_fails() -> None:
    text = render(shipped("refund_approved"), VALUES["refund_approved"])
    text = text.replace("Kind regards,", "It will arrive on 20 December 2026.\n\nKind regards,")
    assert not grounding_check(text, ALLOWED["refund_approved"]).passed


def test_a_wrong_amount_in_a_filled_template_fails() -> None:
    values = {**VALUES["refund_approved"], "refund_amount": "₹9,999.00"}
    text = render(shipped("refund_approved"), values)
    result = grounding_check(text, ALLOWED["refund_approved"])
    assert not result.passed
    assert any(f.kind == "amount" for f in result.unknown)


def test_an_order_id_that_is_not_on_the_record_fails() -> None:
    values = {**VALUES["delivery_status"], "order_id": "ZR-2026-009999"}
    text = render(shipped("delivery_status"), values)
    assert not grounding_check(text, ALLOWED["delivery_status"]).passed
