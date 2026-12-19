"""Entities in the mail text: order numbers and amounts, with format checks (G4).

An entity is kept only if its value really appears in the mail, so the model cannot invent one.
"""

import re
from dataclasses import dataclass

_ORDER = re.compile(
    r"\b(?:order|ord)\s*(?:no\.?|number|id|#)?\s*[:#]?\s*([A-Z]{0,4}-?(?:\d{4}-)?\d{4,12})\b"
    r"|\b(?:invoice|inv|ref(?:erence)?)\b\s{0,3}(?:no\.?|number|id|#)?\s{0,3}[:#]?\s{0,3}"
    r"([A-Z]{1,4}-(?:\d{4}-)?\d{4,12})\b"
    r"|#\s*(\d{4,12})\b",
    re.IGNORECASE,
)
_AMOUNT = re.compile(r"(?:₹|rs\.?|inr)\s*([0-9][0-9,]*(?:\.\d{1,2})?)", re.IGNORECASE)
ORDER_FORMAT = re.compile(r"^[A-Za-z]{0,4}-?(?:\d{4}-)?\d{4,12}$")


@dataclass(frozen=True)
class Entity:
    type: str
    value: str


def extract(text: str) -> list[Entity]:
    found: list[Entity] = []
    for match in _ORDER.finditer(text):
        value = match.group(1) or match.group(2) or match.group(3)
        entity = Entity("order_id", value.upper())
        if entity not in found:
            found.append(entity)
    for match in _AMOUNT.finditer(text):
        entity = Entity("amount", match.group(1).replace(",", ""))
        if entity not in found:
            found.append(entity)
    return found[:10]


def order_id_if_real(value: str | None, text: str) -> Entity | None:
    """The model's order id, but only if it has the right shape and is written in the mail."""
    if not value or not ORDER_FORMAT.match(value):
        return None
    if value.lower() not in text.lower():
        return None
    return Entity("order_id", value.upper())
