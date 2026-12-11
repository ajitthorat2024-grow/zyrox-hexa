"""The answer key for the invented mail: topic, intent, action level and a train/eval split.

A labels file holds keys and labels only, never a subject, a body or an address.
"""

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from zyrox.synthetic.emails import SyntheticEmail

EVAL_SHARE = 0.2


@dataclass(frozen=True)
class Label:
    key: str
    message_id: str
    kind: str  # "support" or "spam"
    topic: str | None
    intent: str | None
    action_level: str | None
    split: str  # "train" or "eval"


def labels_for(emails: list[SyntheticEmail]) -> list[Label]:
    """One label per email, in the same order. Per topic, the first 20% by key hash are held out."""
    by_topic: dict[str, list[str]] = {}
    for e in emails:
        if e.topic:
            by_topic.setdefault(e.topic, []).append(e.key)
    held: set[str] = set()
    for keys in by_topic.values():
        keys.sort(key=lambda k: hashlib.sha256(k.encode()).hexdigest())
        held.update(keys[: max(1, round(len(keys) * EVAL_SHARE))])
    return [
        Label(
            key=e.key,
            message_id=e.message_id,
            kind="spam" if e.is_spam else "support",
            topic=e.topic,
            intent=e.intent,
            action_level=e.action_level,
            split="eval" if e.key in held else "train",
        )
        for e in emails
    ]


def write_labels(path: Path, labels: list[Label]) -> None:
    rows = (json.dumps(asdict(label), sort_keys=True) + "\n" for label in labels)
    path.write_text("".join(rows), encoding="utf-8", newline="\n")


def read_labels(path: Path) -> list[Label]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Label(**json.loads(line)) for line in lines if line.strip()]
