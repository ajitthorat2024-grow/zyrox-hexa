"""Read a policy file into typed rules (ADR-0025). Money is `Decimal`; only `draft` and `person`."""

from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

Mode = Literal["draft", "person"]  # `auto_send` is refused here (fail closed)


class TopicRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Mode
    min_confidence: float | None = None
    max_amount: Decimal | None = None


class PolicyDoc(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int
    currency: str
    sensitive_topics: list[str] = []
    topics: dict[str, TopicRule] = {}


class PolicyDecision(BaseModel):
    """The answer of gate G7. The reason text never repeats a customer value."""

    model_config = ConfigDict(frozen=True)

    mode: Mode
    reason_code: str
    reason_text: str
    policy_version: int


def load_policy(path: Path) -> PolicyDoc:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return PolicyDoc.model_validate(raw)
