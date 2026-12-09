"""The S3 lifecycle backstop must sit just above the product rule, never below it."""

import json
from pathlib import Path

LIFECYCLE = Path(__file__).resolve().parents[2] / "infra" / "s3-lifecycle.json"


def test_backstop_expires_mail_after_the_product_rule_not_before() -> None:
    rules = {r["Filter"]["Prefix"]: r for r in json.loads(LIFECYCLE.read_text("utf-8"))["Rules"]}
    for prefix in ("raw/", "text/"):
        assert rules[prefix]["Status"] == "Enabled"
        assert 90 < rules[prefix]["Expiration"]["Days"] <= 120
