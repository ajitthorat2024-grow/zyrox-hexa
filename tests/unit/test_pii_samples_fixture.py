"""The PII sample fixture is safe and well formed (ADR-0012: invented data only)."""

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

FIXTURE = Path(__file__).parents[1] / "fixtures" / "pii_samples.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))
POSITIVES: list[dict[str, Any]] = DATA["positives"]
NEGATIVES: list[dict[str, Any]] = DATA["negatives"]
ALL = POSITIVES + NEGATIVES
CLASSES = {"email", "phone", "card", "aadhaar", "pan", "upi", "ifsc", "account"}
PR_B_CLASSES = {"name": "[NAME]", "address": "[ADDRESS]"}
TOKENS = {"aadhaar": "[AADHAAR]", "pan": "[PAN]", "upi": "[UPI]", "ifsc": "[IFSC]"}
RESERVED = (".example", ".test", "example.com")
DEVANAGARI_DIGIT = re.compile(r"[\u0966-\u096f]")


def reserved(domain: str) -> bool:
    d = domain.lower().rstrip(".")
    return d.endswith(RESERVED) or d == "example.com"


def test_the_fixture_has_85_positives_and_35_negatives() -> None:
    assert len(POSITIVES) == 85
    assert len(NEGATIVES) == 35


def test_ids_and_texts_are_unique() -> None:
    assert len({s["id"] for s in ALL}) == len(ALL)
    assert len({s["text"] for s in ALL}) == len(ALL)


def test_no_value_is_repeated_between_samples() -> None:
    pairs = [(i["class"], i["value"]) for s in POSITIVES for i in s["pii"]]
    assert len(pairs) == len(set(pairs))


def test_every_positive_has_a_class_a_value_in_its_text_and_an_expected_mask() -> None:
    for sample in POSITIVES:
        assert sample["pii"], sample["id"]
        assert sample["lang"] in {"en", "hinglish", "hi"}
        for item in sample["pii"]:
            assert item["class"] in CLASSES | set(PR_B_CLASSES), sample["id"]
            assert item["value"] in sample["text"], sample["id"]
            assert item["expected"], sample["id"]
            assert item["value"] != item["expected"], sample["id"]


def test_full_token_classes_expect_their_exact_token() -> None:
    for sample in POSITIVES:
        for item in sample["pii"]:
            if item["class"] in TOKENS:
                assert item["expected"] == TOKENS[item["class"]], sample["id"]


def test_name_and_address_items_expect_their_exact_token() -> None:
    for sample in POSITIVES:
        for item in sample["pii"]:
            if item["class"] in PR_B_CLASSES:
                assert item["expected"] == PR_B_CLASSES[item["class"]], sample["id"]


def test_known_names_are_a_list_of_non_empty_strings_and_appear_in_the_text() -> None:
    for sample in ALL:
        names = sample.get("known_names", [])
        assert isinstance(names, list), sample["id"]
        for name in names:
            assert isinstance(name, str) and name.strip(), sample["id"]
            assert name.lower() in sample["text"].lower(), sample["id"]


def test_name_and_address_have_enough_samples_for_a_recall_measure() -> None:
    per_class = Counter(i["class"] for s in POSITIVES for i in s["pii"])
    assert per_class["name"] >= 20
    assert per_class["address"] >= 15


def test_masked_expectations_never_hold_the_original() -> None:
    for sample in POSITIVES:
        for item in sample["pii"]:
            assert item["value"] not in item["expected"]
            assert not re.search(r"\d{6,}", item["expected"])


def test_negatives_have_no_pii_and_keep_strings_present_in_the_text() -> None:
    for sample in NEGATIVES:
        assert sample["pii"] == []
        assert sample["keep"]
        assert all(k in sample["text"] for k in sample["keep"]), sample["id"]


def test_keep_strings_of_positives_are_present_in_the_text() -> None:
    for sample in POSITIVES:
        assert all(k in sample["text"] for k in sample["keep"]), sample["id"]


def test_every_email_and_url_uses_a_reserved_domain() -> None:
    for sample in ALL:
        for domain in re.findall(r"@([A-Za-z0-9.-]+\.[A-Za-z]{2,})", sample["text"]):
            assert reserved(domain), (sample["id"], "not a reserved domain")
        for host in re.findall(r"https?://([^/\s]+)", sample["text"]):
            assert reserved(host), (sample["id"], "not a reserved domain")
        for item in sample["pii"]:
            if item["class"] == "email":
                assert reserved(item["value"].split("@", 1)[1]), sample["id"]


def test_no_well_known_real_mail_provider_appears() -> None:
    blob = json.dumps(DATA, ensure_ascii=False).lower()
    for real in ("gmail", "yahoo", "outlook", "hotmail", "rediff", "icloud", "protonmail"):
        assert real not in blob


def test_each_class_has_enough_samples() -> None:
    per_class = Counter(i["class"] for s in POSITIVES for i in s["pii"])
    for cls in CLASSES | set(PR_B_CLASSES):
        assert per_class[cls] >= 3, cls


def test_hinglish_and_devanagari_samples_are_included() -> None:
    assert sum(1 for s in POSITIVES if s["lang"] == "hinglish") >= 14
    assert sum(1 for s in POSITIVES if s["lang"] == "hi") >= 3
    assert any(DEVANAGARI_DIGIT.search(s["text"]) for s in POSITIVES)
    assert any(DEVANAGARI_DIGIT.search(s["text"]) for s in NEGATIVES)


def test_some_samples_combine_several_classes() -> None:
    assert sum(1 for s in POSITIVES if len({i["class"] for i in s["pii"]}) >= 2) >= 3


def test_names_in_the_fixture_are_plain_words_not_mail_addresses() -> None:
    for sample in POSITIVES:
        for item in sample["pii"]:
            if item["class"] == "name":
                assert "@" not in item["value"], sample["id"]


def test_negatives_include_the_name_and_address_traps() -> None:
    blob = " ".join(s["text"] for s in NEGATIVES)
    for trap in ("Dear Customer", "Sir/Madam", "Team Support", "near the station", "Flat 20%"):
        assert trap in blob, trap
