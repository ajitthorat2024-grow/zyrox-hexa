"""SYN-FIX-c: spam content rules (ADR-0021), pure logic, no database and no network.

Assumed interface (the coder builds it; see the report):
  zyrox.spam.policy.parse_policy(data: dict) -> SpamPolicy       (raises ValueError when invalid)
  zyrox.spam.policy.load_policy(path: Path | None = None) -> SpamPolicy   (None = the real file)
  SpamPolicy.groups: sequence of groups with .name and .rules; each rule has .id and .pattern
  zyrox.spam.filters.content_rules(subject, text, policy) -> Decision | None
      Decision("spam", "spam", score, ["F5:content:<rule id>", ...]) when two different groups hit.
YAML shape: {version: 1, groups: [{name: ..., rules: [{id: ..., pattern: <regex, case-insens>}]}]}
In-memory policies below use plain words only, so they hold for a phrase or a regex reading.
"""

import re
from pathlib import Path
from typing import Any

import pytest

from zyrox.spam.filters import Decision, content_rules
from zyrox.spam.policy import SpamPolicy, load_policy, parse_policy
from zyrox.synthetic.emails import DATA, generate
from zyrox.synthetic.rng import SEED
from zyrox.synthetic.world import build_world

REAL_FILE = Path(__file__).resolve().parents[2] / "policies" / "spam_phrases.yml"


def policy(*groups: tuple[str, list[tuple[str, str]]]) -> SpamPolicy:
    return parse_policy(
        {
            "version": 1,
            "groups": [
                {"name": name, "rules": [{"id": rid, "pattern": pat} for rid, pat in rules]}
                for name, rules in groups
            ],
        }
    )


SMALL = policy(
    ("prize", [("prize_won", "you have won"), ("prize_cash", "cash prize")]),
    ("urgency", [("urgent_now", "act now"), ("urgent_final", "final notice")]),
    ("credentials", [("verify_account", "verify your account")]),
)


def fired(decision: Decision | None) -> set[str]:
    assert decision is not None
    return {f.removeprefix("F5:content:") for f in decision.filters}


# ---- the two-hit rule ----------------------------------------------------------------------------


def test_no_hit_is_not_stopped() -> None:
    assert content_rules("Where is my parcel", "Please tell me when it arrives.", SMALL) is None


def test_one_hit_never_stops_a_mail() -> None:
    assert content_rules("You have won", "hello", SMALL) is None
    assert content_rules("hello", "please verify your account details", SMALL) is None


def test_two_hits_in_the_same_group_never_stop_a_mail() -> None:
    assert content_rules("You have won", "a cash prize is yours", SMALL) is None
    assert content_rules("Act now", "this is your final notice", SMALL) is None


def test_two_hits_from_different_groups_stop_a_mail_as_spam() -> None:
    decision = content_rules("You have won", "Act now to claim it", SMALL)
    assert isinstance(decision, Decision)
    assert (decision.verdict, decision.reason) == ("spam", "spam")
    assert fired(decision) == {"prize_won", "urgent_now"}
    assert all(f.startswith("F5:content:") for f in decision.filters)
    assert decision.score is not None and 0 < decision.score <= 100


def test_the_same_rule_twice_is_one_hit() -> None:
    assert content_rules("you have won", "you have won again, you have won", SMALL) is None


def test_hits_across_three_groups_stop_and_name_every_rule_that_fired() -> None:
    decision = content_rules("Final notice", "you have won, verify your account", SMALL)
    assert fired(decision) == {"urgent_final", "prize_won", "verify_account"}


def test_a_hit_in_the_subject_and_a_hit_in_the_body_count_together() -> None:
    assert content_rules("Final notice", "verify your account", SMALL) is not None


def test_matching_ignores_case() -> None:
    assert content_rules("YOU HAVE WON", "aCt NoW", SMALL) is not None


# ---- what is examined ----------------------------------------------------------------------------


def test_only_the_first_2000_characters_of_the_text_are_examined() -> None:
    filler = "x" * 2500
    assert content_rules("You have won", filler + " act now", SMALL) is None
    assert content_rules("You have won", filler[:1900] + " act now", SMALL) is not None


def test_the_subject_is_examined_in_full() -> None:
    assert content_rules("final notice " + "y" * 3000 + " you have won", "", SMALL) is not None


def test_empty_input_is_not_stopped() -> None:
    assert content_rules("", "", SMALL) is None


def test_the_decision_never_carries_any_message_text() -> None:
    subject, body = "You have won zq-secret-subject", "Act now zq-secret-body"
    decision = content_rules(subject, body, SMALL)
    assert decision is not None
    assert "zq-secret" not in repr(decision)


# ---- the policy loader ---------------------------------------------------------------------------


def test_a_policy_with_a_duplicate_rule_id_is_refused() -> None:
    with pytest.raises(ValueError):
        policy(("a", [("same", "one")]), ("b", [("same", "two")]))


def test_a_policy_with_a_broken_pattern_is_refused() -> None:
    with pytest.raises(ValueError):
        policy(("a", [("bad", "(unclosed")]))


def test_a_policy_with_an_empty_group_is_refused() -> None:
    with pytest.raises(ValueError):
        parse_policy({"version": 1, "groups": [{"name": "empty", "rules": []}]})


def test_the_real_policy_file_exists_and_loads() -> None:
    assert REAL_FILE.is_file()
    loaded = load_policy()
    assert len(loaded.groups) >= 3
    explicit = load_policy(REAL_FILE)
    assert [g.name for g in explicit.groups] == [g.name for g in loaded.groups]


def test_every_real_group_has_at_least_three_patterns_and_ids_are_unique() -> None:
    loaded = load_policy()
    ids: list[str] = []
    for group in loaded.groups:
        assert len(list(group.rules)) >= 3, group.name
        ids += [rule.id for rule in group.rules]
        for rule in group.rules:
            re.compile(rule.pattern)  # a pattern that does not compile fails here
    assert len(ids) == len(set(ids))
    assert len({g.name for g in loaded.groups}) == len(list(loaded.groups))


def test_the_real_policy_never_stores_a_pattern_that_matches_the_empty_string() -> None:
    for group in load_policy().groups:
        for rule in group.rules:
            assert not re.search(rule.pattern, "", re.IGNORECASE), rule.id
            assert not re.search(rule.pattern, "Hello, thank you for your help.", re.IGNORECASE), (
                rule.id
            )


# ---- the real rules against the generator (the eval ADR-0021 asks for) ----


@pytest.fixture(scope="module")
def generated() -> list[Any]:
    return generate(build_world(), count=800, seed=SEED)


def stopped(mail: Any) -> bool:
    return content_rules(mail.subject, mail.body, load_policy()) is not None


def test_the_generator_gives_80_spam_and_720_normal_mails(generated: list[Any]) -> None:
    assert sum(m.is_spam for m in generated) == 80
    assert sum(not m.is_spam for m in generated) == 720


def test_not_one_normal_support_mail_is_stopped(generated: list[Any]) -> None:
    wrongly = [m.key for m in generated if not m.is_spam and stopped(m)]
    assert wrongly == []


def test_at_least_90_percent_of_the_spam_is_stopped(generated: list[Any]) -> None:
    spam = [m for m in generated if m.is_spam]
    caught = sum(stopped(m) for m in spam)
    assert caught >= 72, f"only {caught} of {len(spam)} stopped"


def test_each_of_the_spam_templates_is_stopped() -> None:
    policy_ = load_policy()
    for template in DATA["spam"]:
        subject, body = template.split("|", 1)
        assert content_rules(subject.format(n=50000), body.format(n=50000), policy_) is not None, (
            subject
        )


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Refund for my order", "Please refund my money, the account shows Rs 4,000 taken."),
        ("Account question", "I cannot see my account balance. Please verify the order status."),
        ("Urgent: parcel late", "My parcel is urgent and late. Please act on my order today."),
        ("Invoice", "Please send the invoice for Rs 4,000, the payment went through today."),
        ("Win-back offer", "Thanks for the offer, the discount worked on my order."),
    ],
)
def test_a_normal_mail_about_money_accounts_or_urgency_is_not_stopped(
    subject: str, body: str
) -> None:
    assert content_rules(subject, body, load_policy()) is None
