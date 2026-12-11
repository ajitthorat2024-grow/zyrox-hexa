"""SYN1b: the invented mail, its labels and its MIME form (no database, no network, no LLM).

Interface assumed (from .claude/reports/auto-plan.md):
  zyrox.synthetic.emails: SyntheticEmail(key, message_id, from_addr, from_name, to_addr, subject,
      body, date, attachments, is_spam), generate(world, count=800, seed=SEED, to_addr=...).
      Each attachment is either a bytes-like object, a (filename, bytes) pair, or an object with
      `.data` / `.content` / `.payload` bytes (the helper `pdf_of` accepts all of these).
  zyrox.synthetic.labels: Label(key, message_id, kind, topic, intent, action_level, split),
      labels_for(emails), write_labels(path, labels), read_labels(path).
  zyrox.synthetic.mime: to_mime(email, to_addr) -> bytes.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from email import message_from_bytes, policy
from pathlib import Path
from typing import Any

import pytest

from zyrox.classify.topics import ACTION_LEVELS, COMPANY_INTENTS, COMPANY_TOPICS
from zyrox.synthetic.emails import SyntheticEmail, generate
from zyrox.synthetic.labels import Label, labels_for, read_labels, write_labels
from zyrox.synthetic.mime import to_mime
from zyrox.synthetic.rng import SEED
from zyrox.synthetic.world import World, build_world

ROOT = Path(__file__).resolve().parents[2]
TOPIC_NAMES = tuple(name for name, _ in COMPANY_TOPICS)
SIX_TOPICS = tuple(n for n in TOPIC_NAMES if n != "Other")
RESERVED = re.compile(r"(\.example|\.test|(^|\.)example\.(com|org|net))$")
ADDRESS = re.compile(r"[\w.+-]+@([\w.-]+)")
ORDER_ID = re.compile(r"ZR-2026-\d{6}")
REFUND_ID = re.compile(r"RF-\d{6}")
MESSAGE_ID = re.compile(r"^<syn-\d{4}@synthetic\.example>$")
MONEY = re.compile(r"(?:Rs\.?|INR|₹)\s*([\d,]+(?:\.\d+)?)")
DEMO_HANDLE = "democompany" + "ii718"  # assembled so this file does not hold it

HINGLISH_WORDS = {
    "mera", "meri", "mujhe", "nahi", "nahin", "hai", "hain", "kripya", "bhai", "aap", "abhi",
    "jaldi", "wapas", "paisa", "paise", "kab", "kya", "kyun", "karo", "kijiye", "ka", "ki", "ko",
    "se", "bhej", "bhejo", "mila", "aaya", "aayi", "chahiye", "dena", "diya", "ho", "gaya",
    "gayi", "tak", "dhanyavad", "shukriya", "ji",
}  # fmt: skip
SMS_WORDS = {"pls", "plz", "u", "ur", "msg", "tmrw", "thx", "thnx", "r", "cn", "wil", "txt"}


@pytest.fixture(scope="module")
def world() -> World:
    return build_world()


@pytest.fixture(scope="module")
def emails(world: World) -> list[SyntheticEmail]:
    return generate(world)


@pytest.fixture(scope="module")
def support(emails: list[SyntheticEmail]) -> list[SyntheticEmail]:
    return [e for e in emails if not e.is_spam]


@pytest.fixture(scope="module")
def labels(emails: list[SyntheticEmail]) -> list[Label]:
    return labels_for(emails)


def fingerprint(items: list[Any]) -> str:
    return hashlib.sha256(repr(items).encode()).hexdigest()


def pdf_of(attachment: Any) -> bytes:
    if isinstance(attachment, (bytes, bytearray)):
        return bytes(attachment)
    if isinstance(attachment, tuple):
        return next(bytes(p) for p in attachment if isinstance(p, (bytes, bytearray)))
    for name in ("data", "content", "payload", "body"):
        value = getattr(attachment, name, None)
        if isinstance(value, (bytes, bytearray)):
            return bytes(value)
    raise AssertionError(f"cannot find the bytes of {attachment!r}")


def text_of(email: SyntheticEmail) -> str:
    return f"{email.subject}\n{email.body}"


def label_by_key(labels: list[Label]) -> dict[str, Label]:
    return {label.key: label for label in labels}


def order_money(world: World) -> dict[str, set[Decimal]]:
    """Every amount that is true for an order: its total and its refunds."""
    made: dict[str, set[Decimal]] = {o.order_id: {o.total} for o in world.orders}
    for refund in world.refunds:
        made[refund.order_id].add(refund.amount)
    return made


def classify_mentions(world: World, email: SyntheticEmail) -> bool:
    """True when the mail refers only to things that exist in the world."""
    orders = {o.order_id for o in world.orders}
    refunds = {r.refund_id for r in world.refunds}
    senders = {c.email for c in world.customers}
    text = text_of(email)
    return (
        email.from_addr in senders
        and all(i in orders for i in ORDER_ID.findall(text))
        and all(i in refunds for i in REFUND_ID.findall(text))
    )


# 1. determinism -------------------------------------------------------------------------------


def test_the_same_seed_gives_the_same_emails_and_labels(world: World) -> None:
    first, second = generate(world, count=200, seed=5), generate(world, count=200, seed=5)
    assert fingerprint(first) == fingerprint(second)
    assert fingerprint(labels_for(first)) == fingerprint(labels_for(second))


def test_a_different_seed_gives_different_emails(world: World) -> None:
    assert fingerprint(generate(world, count=200, seed=5)) != fingerprint(
        generate(world, count=200, seed=6)
    )


def test_generation_does_not_depend_on_the_clock_or_the_process() -> None:
    code = (
        "import hashlib;from zyrox.synthetic.emails import generate;"
        "from zyrox.synthetic.world import build_world;"
        "print(hashlib.sha256(repr(generate(build_world(seed=3),count=120,seed=3)).encode())"
        ".hexdigest())"
    )
    runs = {
        subprocess.run(  # noqa: S603
            [sys.executable, "-c", code],
            cwd=ROOT,
            env={**os.environ, "PYTHONHASHSEED": str(hash_seed), "LLM_MODE": "fake"},
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        ).stdout.strip()
        for hash_seed in (1, 2)
    }
    assert len(runs) == 1


# 2. counts, ids, topics -----------------------------------------------------------------------


def test_exactly_800_emails_with_80_spam(emails: list[SyntheticEmail]) -> None:
    assert len(emails) == 800
    assert sum(e.is_spam for e in emails) == 80


def test_spam_is_exactly_ten_percent_for_other_sizes(world: World) -> None:
    made = generate(world, count=200, seed=SEED)
    assert len(made) == 200
    assert sum(e.is_spam for e in made) == 20


def test_keys_and_message_ids_are_unique_and_follow_the_pattern(
    emails: list[SyntheticEmail],
) -> None:
    assert len({e.key for e in emails}) == 800
    assert len({e.message_id for e in emails}) == 800
    assert all(MESSAGE_ID.match(e.message_id) for e in emails)
    assert emails[0].message_id == "<syn-0001@synthetic.example>"
    assert emails[-1].message_id == "<syn-0800@synthetic.example>"


def test_support_mail_covers_all_six_topics_and_other(
    support: list[SyntheticEmail], labels: list[Label]
) -> None:
    by_key = label_by_key(labels)
    topics = Counter(by_key[e.key].topic for e in support)
    for topic in TOPIC_NAMES:
        assert topics[topic] > 0, topic
    assert all(topics[t] >= 40 for t in SIX_TOPICS), topics


def test_every_label_uses_the_repos_own_topic_intent_and_action_lists(
    labels: list[Label],
) -> None:
    for label in labels:
        if label.kind == "spam":
            continue
        assert label.topic in TOPIC_NAMES
        assert label.intent in COMPANY_INTENTS
        assert label.action_level in ACTION_LEVELS


def test_intents_fit_their_topic(labels: list[Label]) -> None:
    allowed = {
        "Refunds": {"REFUND_STATUS", "REFUND_REQUEST"},
        "Orders": {"ORDER_STATUS", "CANCEL_ORDER", "ADDRESS_CHANGE"},
        "Delivery": {"DELIVERY_ISSUE"},
        "Billing": {"INVOICE_REQUEST", "PAYMENT_ISSUE"},
        "Complaints": {"COMPLAINT"},
        "Sales": {"SALES_ENQUIRY"},
    }
    for label in labels:
        if label.topic in allowed:
            assert label.intent in allowed[label.topic], (label.topic, label.intent)


def test_every_support_topic_has_a_real_spread_of_intents_where_the_topic_allows_it(
    labels: list[Label],
) -> None:
    for topic, minimum in (("Refunds", 2), ("Orders", 2)):
        assert len({lb.intent for lb in labels if lb.topic == topic}) >= minimum


def test_spam_labels_have_no_topic_intent_or_action_level(
    emails: list[SyntheticEmail], labels: list[Label]
) -> None:
    spam_keys = {e.key for e in emails if e.is_spam}
    spam = [lb for lb in labels if lb.key in spam_keys]
    assert len(spam) == 80
    for label in spam:
        assert label.kind == "spam"
        assert (label.topic, label.intent, label.action_level) == (None, None, None)
    assert all(lb.kind == "support" for lb in labels if lb.key not in spam_keys)


def test_no_support_email_is_empty_and_dates_are_recent_and_timezone_aware(
    emails: list[SyntheticEmail],
) -> None:
    for e in emails:
        assert e.subject.strip() and e.body.strip()
        assert e.date.tzinfo is not None
    span = max(e.date for e in emails) - min(e.date for e in emails)
    assert span.days <= 31


# 3. style mix ---------------------------------------------------------------------------------


def words(text: str) -> list[str]:
    return re.findall(r"[a-z]+", text.lower())


def test_about_forty_percent_of_support_mail_is_hinglish(support: list[SyntheticEmail]) -> None:
    hits = sum(len(HINGLISH_WORDS & set(words(e.body))) >= 2 for e in support)
    assert 0.30 <= hits / len(support) <= 0.50, hits / len(support)


def test_hinglish_stays_in_roman_script(emails: list[SyntheticEmail]) -> None:
    for e in emails:
        assert not re.search(r"[ऀ-ॿ]", text_of(e)), e.key


def test_some_mail_has_typos_but_not_most(world: World, support: list[SyntheticEmail]) -> None:
    known = {w for c in world.customers for w in words(c.name + " " + c.city)}
    known |= {
        w
        for name, _ in __import__("zyrox.synthetic.world", fromlist=["CATALOG"]).CATALOG
        for w in words(name)
    }
    counts = Counter(w for e in support for w in set(words(e.body)))
    typo = 0
    for e in support:
        tokens = set(words(e.body))
        rare = {w for w in tokens if counts[w] <= 2 and len(w) > 3 and w not in known}
        typo += bool(tokens & SMS_WORDS) or bool(rare)
    assert 0.08 <= typo / len(support) <= 0.40, typo / len(support)


def test_five_to_ten_percent_of_mail_has_one_pdf(emails: list[SyntheticEmail]) -> None:
    with_pdf = [e for e in emails if e.attachments]
    assert 0.05 * 800 <= len(with_pdf) <= 0.10 * 800, len(with_pdf)
    assert all(len(e.attachments) == 1 for e in with_pdf)
    assert not any(e.is_spam for e in with_pdf)


def test_every_pdf_is_a_well_formed_minimal_pdf(emails: list[SyntheticEmail]) -> None:
    pdfs = [pdf_of(a) for e in emails for a in e.attachments]
    assert pdfs
    for data in pdfs:
        assert data.startswith(b"%PDF-")
        assert data.rstrip().endswith(b"%%EOF")
        assert b"/Type /Catalog" in data or b"/Type/Catalog" in data
        assert data.count(b" obj") >= 3
        offset = int(re.search(rb"startxref\s+(\d+)", data).group(1))  # type: ignore[union-attr]
        assert data[offset : offset + 4] == b"xref"
        assert max(len(d) for d in pdfs) < 20_000


def test_the_pdf_object_offsets_point_at_their_objects(emails: list[SyntheticEmail]) -> None:
    data = pdf_of(next(a for e in emails for a in e.attachments))
    table = data[int(re.search(rb"startxref\s+(\d+)", data).group(1)) :]  # type: ignore[union-attr]
    entries = re.findall(rb"(\d{10}) \d{5} n", table)
    assert entries
    for number, offset in enumerate(entries, start=1):
        assert data[int(offset) :].startswith(f"{number} 0 obj".encode()), number


def test_the_pdf_text_holds_no_real_looking_address(emails: list[SyntheticEmail]) -> None:
    for e in emails:
        for a in e.attachments:
            for domain in ADDRESS.findall(pdf_of(a).decode("latin-1")):
                assert RESERVED.search(domain), domain


# 4. reserved domains, nothing real ------------------------------------------------------------


def all_addresses(emails: list[SyntheticEmail]) -> list[str]:
    found: list[str] = []
    for e in emails:
        found += [e.from_addr, e.to_addr]
        found += [m.group(0) for m in ADDRESS.finditer(text_of(e))]
        found += [m.group(0) for m in ADDRESS.finditer(e.from_name)]
    return found


def test_every_address_in_every_mail_uses_a_reserved_domain(
    emails: list[SyntheticEmail],
) -> None:
    found = all_addresses(emails)
    assert found
    for address in found:
        domain = address.rsplit("@", 1)[1].lower()
        assert RESERVED.search(domain), domain


def test_the_to_address_is_the_one_asked_for(world: World) -> None:
    made = generate(world, count=50, seed=1, to_addr="inbox@shop.test")
    assert {e.to_addr for e in made} == {"inbox@shop.test"}
    assert {e.to_addr for e in generate(world, count=20)} == {"support@demo-retail.example"}


def test_the_demo_mailbox_address_is_in_no_generated_artifact(
    emails: list[SyntheticEmail], labels: list[Label], tmp_path: Path
) -> None:
    path = tmp_path / "labels.jsonl"
    write_labels(path, labels)
    blob = path.read_text(encoding="utf-8") + repr(emails) + repr(labels)
    blob += "".join(
        to_mime(e, "support@demo-retail.example").decode("utf-8", "replace") for e in emails[:50]
    )
    assert DEMO_HANDLE not in blob.lower()
    assert "@gmail." not in blob.lower() and "@googlemail." not in blob.lower()


def test_the_generator_source_holds_no_demo_address_or_real_domain() -> None:
    for path in (ROOT / "src" / "zyrox" / "synthetic").glob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert DEMO_HANDLE not in source.lower(), path.name
        for domain in ADDRESS.findall(source):
            assert RESERVED.search(domain.lower()), (path.name, domain)


# 5. consistency with the world ----------------------------------------------------------------


def test_known_mail_mentions_only_things_that_exist_with_the_right_amounts(
    world: World, support: list[SyntheticEmail]
) -> None:
    orders = {o.order_id: o for o in world.orders}
    refunds = {r.refund_id: r for r in world.refunds}
    customers = {c.email: c for c in world.customers}
    money = order_money(world)
    known = [e for e in support if classify_mentions(world, e)]
    assert len(known) > 600
    for e in known:
        sender = customers[e.from_addr]
        assert e.from_name == sender.name or sender.name.split()[0] in e.from_name
        text = text_of(e)
        mentioned = ORDER_ID.findall(text)
        for order_id in mentioned:
            assert orders[order_id].customer_key == sender.key, e.key
        for refund_id in REFUND_ID.findall(text):
            assert orders[refunds[refund_id].order_id].customer_key == sender.key, e.key
        allowed: set[Decimal] = set()
        for order_id in mentioned:
            allowed |= money[order_id]
        for refund_id in REFUND_ID.findall(text):
            allowed.add(refunds[refund_id].amount)
        for raw in MONEY.findall(text):
            try:
                amount = Decimal(raw.replace(",", ""))
            except InvalidOperation:
                continue
            assert amount in allowed, (e.key, amount)


def test_mail_that_names_a_customer_uses_a_name_from_the_world(
    world: World, support: list[SyntheticEmail]
) -> None:
    names = {c.name for c in world.customers}
    for e in support:
        if classify_mentions(world, e):
            assert any(n in e.body or n in e.from_name for n in names), e.key


def test_refund_status_mail_refers_to_a_refund_that_exists(
    world: World, support: list[SyntheticEmail], labels: list[Label]
) -> None:
    by_key = label_by_key(labels)
    refunds = {r.refund_id: r for r in world.refunds}
    with_refund = {r.order_id for r in world.refunds}
    checked = 0
    for e in support:
        if by_key[e.key].intent != "REFUND_STATUS" or not classify_mentions(world, e):
            continue
        text = text_of(e)
        ids = REFUND_ID.findall(text)
        assert ids or ORDER_ID.findall(text), e.key
        assert all(i in refunds for i in ids)
        if not ids:
            assert any(o in with_refund for o in ORDER_ID.findall(text)), e.key
        checked += 1
    assert checked >= 20


def test_about_ten_percent_mention_something_unknown(
    world: World, support: list[SyntheticEmail]
) -> None:
    unknown = [e for e in support if not classify_mentions(world, e)]
    assert 0.06 <= len(unknown) / len(support) <= 0.14, len(unknown) / len(support)


def test_unknown_mail_really_is_unknown_in_the_world(
    world: World, support: list[SyntheticEmail]
) -> None:
    orders = {o.order_id for o in world.orders}
    senders = {c.email for c in world.customers}
    for e in support:
        if classify_mentions(world, e):
            continue
        unknown_sender = e.from_addr not in senders
        unknown_order = any(i not in orders for i in ORDER_ID.findall(text_of(e)))
        assert unknown_sender or unknown_order, e.key


def test_spam_never_mentions_the_worlds_orders_or_customers(
    world: World, emails: list[SyntheticEmail]
) -> None:
    orders = {o.order_id for o in world.orders}
    senders = {c.email for c in world.customers}
    for e in emails:
        if e.is_spam:
            assert e.from_addr not in senders
            assert not (set(ORDER_ID.findall(text_of(e))) & orders)


# 6. labels file -------------------------------------------------------------------------------


def test_labels_round_trip_through_the_jsonl_file(labels: list[Label], tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    write_labels(path, labels)
    assert read_labels(path) == labels


def test_the_labels_file_has_only_keys_message_ids_and_label_fields(
    emails: list[SyntheticEmail], labels: list[Label], tmp_path: Path
) -> None:
    path = tmp_path / "labels.jsonl"
    write_labels(path, labels)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 800
    fields = {"key", "message_id", "kind", "topic", "intent", "action_level", "split"}
    for line in lines:
        row = json.loads(line)
        assert set(row) == fields
        assert MESSAGE_ID.match(row["message_id"])
    blob = path.read_text(encoding="utf-8")
    assert not ADDRESS.search(MESSAGE_ID_STRIP.sub("", blob))
    for e in emails[:200]:
        assert e.subject not in blob
        assert e.body[:40] not in blob


MESSAGE_ID_STRIP = re.compile(r"syn-\d{4}@synthetic\.example")


def test_labels_are_keyed_by_message_id_in_the_same_order_as_the_mail(
    emails: list[SyntheticEmail], labels: list[Label]
) -> None:
    assert [lb.message_id for lb in labels] == [e.message_id for e in emails]
    assert [lb.key for lb in labels] == [e.key for e in emails]


def test_the_same_seed_writes_the_same_bytes(world: World, tmp_path: Path) -> None:
    for name in ("a", "b"):
        write_labels(tmp_path / name, labels_for(generate(world, count=200, seed=9)))
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()


def test_the_split_is_about_eighty_twenty_and_covers_every_topic(
    labels: list[Label],
) -> None:
    support = [lb for lb in labels if lb.kind == "support"]
    assert {lb.split for lb in support} == {"train", "eval"}
    share = sum(lb.split == "eval" for lb in support) / len(support)
    assert 0.15 <= share <= 0.25, share
    for topic in SIX_TOPICS:
        splits = {lb.split for lb in support if lb.topic == topic}
        assert splits == {"train", "eval"}, topic
        mine = [lb for lb in support if lb.topic == topic]
        assert 0.10 <= sum(lb.split == "eval" for lb in mine) / len(mine) <= 0.35, topic


def test_the_split_is_deterministic_and_not_tied_to_position(
    world: World,
) -> None:
    one = [lb.split for lb in labels_for(generate(world, count=300, seed=2))]
    two = [lb.split for lb in labels_for(generate(world, count=300, seed=2))]
    assert one == two
    assert one != sorted(one)  # evaluation rows are spread, not all at the end


# 7. MIME --------------------------------------------------------------------------------------


def test_to_mime_parses_and_carries_the_ids_and_the_marker(emails: list[SyntheticEmail]) -> None:
    sample = next(e for e in emails if not e.is_spam and not e.attachments)
    parsed = message_from_bytes(to_mime(sample, "desk@demo-retail.example"), policy=policy.default)
    assert parsed["Message-ID"] == sample.message_id
    assert parsed["X-Synthetic"] == "1"
    assert parsed["Subject"] == sample.subject
    assert "desk@demo-retail.example" in parsed["To"]
    assert sample.from_addr in parsed["From"]
    assert parsed["Date"]
    body = parsed.get_body(preferencelist=("plain",))
    assert body is not None
    assert body.get_content().strip() == sample.body.strip()
    assert body.get_content_charset() == "utf-8"


def test_to_mime_rewrites_the_recipient(emails: list[SyntheticEmail]) -> None:
    raw = to_mime(emails[0], "other@shop.test")
    assert b"other@shop.test" in raw
    assert emails[0].to_addr.encode() not in raw or emails[0].to_addr == "other@shop.test"


def test_a_pdf_attachment_round_trips_through_mime(emails: list[SyntheticEmail]) -> None:
    sample = next(e for e in emails if e.attachments)
    parsed = message_from_bytes(to_mime(sample, "desk@demo-retail.example"), policy=policy.default)
    parts = [p for p in parsed.iter_attachments()]
    assert len(parts) == 1
    assert parts[0].get_content_type() == "application/pdf"
    assert parts[0].get_filename()
    assert parts[0].get_payload(decode=True) == pdf_of(sample.attachments[0])


def test_mail_without_an_attachment_has_no_attachment_part(emails: list[SyntheticEmail]) -> None:
    sample = next(e for e in emails if not e.attachments)
    parsed = message_from_bytes(to_mime(sample, "desk@demo-retail.example"), policy=policy.default)
    assert list(parsed.iter_attachments()) == []


def test_every_mail_converts_and_parses(emails: list[SyntheticEmail]) -> None:
    for e in emails:
        parsed = message_from_bytes(to_mime(e, "desk@demo-retail.example"), policy=policy.default)
        assert parsed["Message-ID"] == e.message_id


# 16 (generate command), nothing written to the repo -------------------------------------------


def run_generate(out: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "scripts.seed_synthetic", "generate", "--out", str(out), *extra],
        cwd=ROOT,
        env={**os.environ, "ENVIRONMENT": "local", "LLM_MODE": "fake"},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def test_the_generate_command_writes_labels_and_a_summary(tmp_path: Path) -> None:
    out = tmp_path / "synthetic"
    result = run_generate(out)
    assert result.returncode == 0, result.stderr
    assert len(read_labels(out / "labels.jsonl")) == 800
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["spam"] == 80
    blob = json.dumps(summary)
    assert "Refunds" in blob
    assert not ADDRESS.search(blob)
    assert {p.name for p in out.iterdir()} == {"labels.jsonl", "summary.json"}


def test_the_generate_command_prints_counts_and_no_mail_text(
    tmp_path: Path, emails: list[SyntheticEmail]
) -> None:
    result = run_generate(tmp_path / "o")
    shown = result.stdout + result.stderr
    assert "800" in shown
    assert not ADDRESS.search(shown)
    for e in emails[:100]:
        assert e.subject not in shown
        assert e.body[:40] not in shown


def test_the_generate_command_is_repeatable_and_honours_count_and_seed(tmp_path: Path) -> None:
    assert run_generate(tmp_path / "a", "--seed", "11", "--count", "100").returncode == 0
    assert run_generate(tmp_path / "b", "--seed", "11", "--count", "100").returncode == 0
    assert (tmp_path / "a" / "labels.jsonl").read_bytes() == (
        tmp_path / "b" / "labels.jsonl"
    ).read_bytes()
    assert len(read_labels(tmp_path / "a" / "labels.jsonl")) == 100


def test_the_generate_command_creates_no_mail_files_in_the_repo(tmp_path: Path) -> None:
    before = {
        p
        for p in ROOT.rglob("*")
        if p.suffix in {".eml", ".mbox", ".pdf"}
        and ".venv" not in p.parts
        and "node_modules" not in p.parts
    }
    assert run_generate(tmp_path / "o", "--count", "100").returncode == 0
    after = {
        p
        for p in ROOT.rglob("*")
        if p.suffix in {".eml", ".mbox", ".pdf"}
        and ".venv" not in p.parts
        and "node_modules" not in p.parts
    }
    assert after == before
    assert not list(tmp_path.rglob("*.eml")) and not list(tmp_path.rglob("*.pdf"))


def test_the_modules_write_no_mail_to_logs_or_files() -> None:
    for name in ("emails.py", "labels.py", "mime.py"):
        source = (ROOT / "src" / "zyrox" / "synthetic" / name).read_text(encoding="utf-8")
        assert "print(" not in source, name
        assert "logging" not in source and "logger" not in source, name
        assert ".eml" not in source and ".mbox" not in source, name


def test_the_generate_command_still_refuses_outside_local(tmp_path: Path) -> None:
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "scripts.seed_synthetic", "generate", "--out", str(tmp_path)],
        cwd=ROOT,
        env={**os.environ, "ENVIRONMENT": "production", "LLM_MODE": "fake"},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode != 0
    assert not list(tmp_path.iterdir())
