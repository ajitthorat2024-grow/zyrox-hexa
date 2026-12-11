"""The invented mail: English, Hinglish and typo variants about the invented world.

No LLM, no clock, no network. Every id, name and amount named in a mail comes from the world, except
the ~10% "no match" mails, which name a sender or order the world does not have. Templates are
data in `templates.json` ("subject|body", with {order} {refund} {amount} {item} {city}).
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from random import Random
from typing import Any

from zyrox.synthetic.rng import SEED, rng
from zyrox.synthetic.world import ANCHOR, CITIES, FIRST_NAMES, LAST_NAMES, World

DEFAULT_TO = "support@demo-retail.example"
SPAN_SECONDS = 30 * 24 * 3600
DATA: dict[str, Any] = json.loads(
    (Path(__file__).parent / "templates.json").read_text(encoding="utf-8")
)
INTENTS: dict[str, dict[str, Any]] = DATA["intents"]  # topic, action, weight, en, hi per intent
SMS = {"please": "pls", "thanks": "thx", "your": "ur", "you": "u", "message": "msg"}


@dataclass(frozen=True)
class Attachment:
    filename: str
    data: bytes


@dataclass(frozen=True)
class SyntheticEmail:
    key: str
    message_id: str
    from_addr: str
    from_name: str
    to_addr: str
    subject: str
    body: str
    date: datetime
    attachments: tuple[Attachment, ...]
    is_spam: bool
    topic: str | None = None
    intent: str | None = None
    action_level: str | None = None


def pdf_bytes(lines: list[str]) -> bytes:
    """A one-page PDF with a correct cross-reference table, built by hand."""
    text = "BT /F1 12 Tf 50 780 Td 16 TL " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(text)} >>\nstream\n{text}\nendstream".encode("latin-1"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    size = len(objects) + 1
    table = b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    return (
        out
        + f"xref\n0 {size}\n0000000000 65535 f \n".encode()
        + table
        + f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF\n".encode()
    )


def _typo(stream: Random, text: str) -> str:
    """Chat-style shortcuts, or one dropped letter when the text has none to shorten."""
    short = re.sub(
        r"\b(please|thanks|your|you|message)\b",
        lambda m: SMS[m.group(1).lower()],
        text,
        flags=re.IGNORECASE,
    )
    words = re.findall(r"\b[a-z]{6,}\b", text)
    if short != text or not words:
        return short
    word = stream.choice(words)
    cut = stream.randint(1, len(word) - 2)
    return text.replace(word, word[:cut] + word[cut + 1 :], 1)


def _spam(stream: Random, key: str, when: datetime, to_addr: str) -> SyntheticEmail:
    subject, body = stream.choice(DATA["spam"]).split("|", 1)
    n = stream.randint(10, 99) * 1000
    domain = f"promo-{stream.randint(1, 9)}.example"
    return SyntheticEmail(
        key=key,
        message_id=f"<{key}@synthetic.example>",
        from_addr=f"deal{stream.randint(100, 999)}@{domain}",
        from_name=stream.choice(("Prize Desk", "Best Deals", "Account Team")),
        to_addr=to_addr,
        subject=subject.format(n=n),
        body=body.format(n=n),
        date=when,
        attachments=(),
        is_spam=True,
    )


def _support(
    stream: Random, world: World, key: str, when: datetime, to_addr: str
) -> SyntheticEmail:
    intent = stream.choices(list(INTENTS), [v["weight"] for v in INTENTS.values()])[0]
    spec = INTENTS[intent]
    hindi = stream.random() < 0.4
    subject, body = stream.choice(spec["hi" if hindi else "en"]).split("|", 1)
    if intent == "REFUND_STATUS":
        refund = stream.choice(world.refunds)
        order = next(o for o in world.orders if o.order_id == refund.order_id)
        refund_id, amount = refund.refund_id, refund.amount
    else:
        order, refund_id, amount = stream.choice(world.orders), "", None
    amount = order.total if amount is None else amount
    owner = next(c for c in world.customers if c.key == order.customer_key)
    name, addr, city, order_id = owner.name, owner.email, owner.city, order.order_id
    if stream.random() < 0.1:  # a mail the world cannot match: a made-up order or a stranger
        uses_order = "{order}" in subject + body
        if not uses_order or stream.random() < 0.5:
            first, last = stream.choice(FIRST_NAMES), stream.choice(LAST_NAMES)
            name, city = f"{first} {last}", stream.choice(CITIES)
            addr = f"{first}.{last}@walkin.example".lower()
        order_id = f"ZR-2026-9{stream.randint(0, 99999):05d}"
        refund_id = f"RF-9{order_id[-5:]}" if refund_id else ""
    fields = {
        "order": order_id,
        "refund": refund_id,
        "amount": amount,
        "item": order.items[0][0],
        "city": city,
    }
    closing = stream.choice(DATA["closings_hi" if hindi else "closings_en"])
    text = f"{body.format(**fields)}\n\n{closing}\n{name}"
    if stream.random() < 0.2:
        text = _typo(stream, text)
    pdf = Attachment(f"order-{order_id}.pdf", pdf_bytes([f"Order {order_id}", f"Rs {amount}"]))
    return SyntheticEmail(
        key=key,
        message_id=f"<{key}@synthetic.example>",
        from_addr=addr,
        from_name=name,
        to_addr=to_addr,
        subject=subject.format(**fields),
        body=text,
        date=when,
        attachments=(pdf,) if stream.random() < 0.08 else (),
        is_spam=False,
        topic=spec["topic"],
        intent=intent,
        action_level=spec["action"],
    )


def generate(
    world: World, count: int = 800, seed: int = SEED, to_addr: str = DEFAULT_TO
) -> list[SyntheticEmail]:
    """`count` invented emails, exactly 10% spam, the same for the same world and seed."""
    stream = rng(seed, "emails")
    spam_at = set(stream.sample(range(count), count // 10))
    made: list[SyntheticEmail] = []
    for i in range(count):
        key = f"syn-{i + 1:04d}"
        when = ANCHOR + timedelta(seconds=i * SPAN_SECONDS // count + stream.randint(0, 60))
        if i in spam_at:
            made.append(_spam(stream, key, when, to_addr))
        else:
            made.append(_support(stream, world, key, when, to_addr))
    return made
