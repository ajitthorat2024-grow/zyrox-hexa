"""Settings rules list: the tenant's active policy version, readable by any signed-in role.

No row yet: the default file is shown as v1 and nothing is written (a GET has no side effects).
`pending` stays empty until policy proposals exist.
"""

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Response

from apps.api import schemas as s
from apps.api.deps import EngineDep, IdentityDep
from zyrox.common.db import tenant_session
from zyrox.policy.loader import PolicyDoc
from zyrox.policy.store import read_policy

router = APIRouter(prefix="/api/v1", tags=["policies"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}


def policy_to_topics(doc: PolicyDoc) -> list[s.TopicRule]:
    """Topics in file order, then sensitive topics not already listed (always a person)."""
    rules: list[s.TopicRule] = []
    for name, rule in doc.topics.items():
        amount = (
            None
            if rule.max_amount is None
            else s.Money(amount=format(rule.max_amount, "f"), currency=doc.currency)
        )
        rules.append(
            s.TopicRule(
                topic=name,
                mode=rule.mode,
                min_confidence=1.0 if rule.min_confidence is None else rule.min_confidence,
                max_amount=amount,
            )
        )
    for name in doc.sensitive_topics:
        if name not in doc.topics:
            rules.append(s.TopicRule(topic=name, mode="person", min_confidence=1.0))
    return rules


@router.get(
    "/policies/current",
    operation_id="get_policies_current",
    response_model=s.Policy,
    responses=PROBLEM,
)
def get_current_policy(engine: EngineDep, who: IdentityDep, response: Response) -> s.Policy:
    response.headers["X-Trace-Id"] = uuid4().hex
    with tenant_session(engine, who.tenant_id) as session:
        version, doc = read_policy(session)
    return s.Policy(version=version, topics=policy_to_topics(doc), pending=None)
