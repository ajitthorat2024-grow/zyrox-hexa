"""Gate G7: may the platform draft a reply, or must a person take this mail? (ADR-0025).

Pure logic. Any doubt decides `person`. The reason text names the rule, never a customer value.
"""

from decimal import Decimal

from zyrox.policy.loader import PolicyDecision, PolicyDoc

REFUNDS = "Refunds"


def decide(
    doc: PolicyDoc,
    version: int,
    *,
    topic: str,
    intent: str,
    confidence: float,
    needs_person: bool,
    amount: Decimal | None,
    currency: str | None,
) -> PolicyDecision:
    def person(code: str, text: str) -> PolicyDecision:
        return PolicyDecision(
            mode="person", reason_code=code, reason_text=text, policy_version=version
        )

    if topic in doc.sensitive_topics:
        return person("sensitive_topic", "This topic always goes to a person.")
    if needs_person:
        return person("needs_person", "The message was flagged for a person.")
    rule = doc.topics.get(topic)
    if rule is None or rule.min_confidence is None:
        return person("no_policy", "No complete rule covers this topic.")
    if topic == REFUNDS and rule.max_amount is None:
        return person("no_policy", "No complete rule covers this topic.")
    if rule.mode != "draft":
        return person("rule_person", "The rule for this topic sends it to a person.")
    if confidence < rule.min_confidence:
        return person("low_confidence", "Confidence is below the minimum for this topic.")
    if rule.max_amount is not None:
        if amount is None:
            return person("amount_missing", "The amount is not known, so a person checks it.")
        if currency != doc.currency:
            return person("currency_mismatch", "The currency differs from the policy currency.")
        if amount > rule.max_amount:
            return person("amount_over_limit", "The amount is above the limit for this topic.")
    return PolicyDecision(
        mode="draft",
        reason_code="within_policy",
        reason_text="Within the rules, so a draft may be written.",
        policy_version=version,
    )
