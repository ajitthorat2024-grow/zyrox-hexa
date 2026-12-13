"""Who is this sender? Email first, then a quoted order id, then a phone number (Guide 9.8, G6a).

Only a sender email that matches exactly one record is the verified owner. An order id or a phone
number found in the mail can point at a record but never proves ownership, so those matches are
always `owner_verified=False`. The result holds ids and the method only. Phone numbers are read
from the body here, used for the lookup and dropped: they are never returned or stored. Errors
from the customer system are not caught; the caller retries.
"""

import re
from typing import Literal

from pydantic import BaseModel

from zyrox.classify.entities import Entity
from zyrox.customer.connector import CustomerConnector

MAX_PHONES = 3  # at most this many numbers from one mail are looked up

_PHONE = re.compile(r"(?<!\d)(?:(?:\+?91|0)[\s-]?)?([6-9]\d{4})[\s-]?(\d{5})(?!\d)")


class Match(BaseModel):
    ref: str | None
    method: Literal["email", "order_id", "phone", "none"]
    owner_verified: bool


NO_MATCH = Match(ref=None, method="none", owner_verified=False)


def phones_in(body: str) -> list[str]:
    """Indian mobile numbers in the text as 10 digits, each once, in order of appearance."""
    found: list[str] = []
    for m in _PHONE.finditer(body):
        digits = m.group(1) + m.group(2)
        if digits not in found:
            found.append(digits)
    return found[:MAX_PHONES]


def resolve(
    connector: CustomerConnector, *, sender_email: str, entities: list[Entity], body: str
) -> Match:
    sender = sender_email.strip()
    if sender:
        by_email = connector.find_by_email(sender)
        if len(by_email) == 1:
            return Match(ref=by_email[0].ref, method="email", owner_verified=True)
        if len(by_email) > 1:
            return NO_MATCH  # two people share this address: never guess
    for entity in entities:
        if entity.type != "order_id":
            continue
        found = connector.find_by_order(entity.value)
        if found is not None:
            return Match(ref=found[0].ref, method="order_id", owner_verified=False)
    for number in phones_in(body):
        by_phone = connector.find_by_phone(number)
        if len(by_phone) == 1:
            return Match(ref=by_phone[0].ref, method="phone", owner_verified=False)
    return NO_MATCH
