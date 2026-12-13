"""Add the two classify_eval runs of 2026-12-13: `python -m scripts.backfill_eval_runs`.

Counts only (topic names and numbers), written by hand from the saved output of those runs. Safe to
run again: a run already added is skipped. Rows are marked `source = 'backfill'`.
"""

import argparse
import sys
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import create_engine, text

from zyrox.classify.evaluation import save_backfill_run
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine, tenant_session

MODEL = "qwen3:4b-instruct"
LABELLED = 720


def _topics(totals: dict[str, tuple[int, int]]) -> dict[str, dict[str, int]]:
    return {name: {"total": t, "correct": c} for name, (t, c) in totals.items()}


def _mistakes(pairs: list[tuple[str, str, int]]) -> list[dict[str, Any]]:
    return [{"label": a, "predicted": b, "count": n} for a, b, n in pairs]


# 17:27 IST and 21:15 IST on 2026-12-13. Times are approximate.
RUNS: list[tuple[datetime, dict[str, Any]]] = [
    (
        datetime(2026, 12, 13, 11, 57, tzinfo=UTC),
        {
            "labelled": LABELLED,
            "accuracy": 668 / LABELLED,
            "model": MODEL,
            "prompt_version": 4,
            "human_correct": 4,
            "human_total": 5,
            "synthetic_correct": 529,
            "synthetic_total": 572,
            "held_out_correct": 135,
            "held_out_total": 143,
            "flagged": 31,
            "avg_seconds": 6.9,
            "by_method": _topics({"rule": (208, 208), "llm": (512, 460)}),
            "per_topic": _topics(
                {
                    "Orders": (155, 154),
                    "Refunds": (133, 133),
                    "Complaints": (96, 96),
                    "Sales": (94, 94),
                    "Billing": (101, 85),
                    "Delivery": (96, 71),
                    "Other": (45, 35),
                }
            ),
            "confusion": _mistakes(
                [
                    ("Delivery", "Complaints", 25),
                    ("Billing", "Complaints", 9),
                    ("Billing", "Refunds", 7),
                    ("Other", "Sales", 6),
                    ("Other", "Delivery", 4),
                    ("Orders", "Sales", 1),
                ]
            ),
        },
    ),
    (
        datetime(2026, 12, 13, 15, 45, tzinfo=UTC),
        {
            "labelled": LABELLED,
            "accuracy": 664 / LABELLED,
            "model": MODEL,
            "prompt_version": 5,
            "human_correct": 4,
            "human_total": 5,
            "synthetic_correct": 529,
            "synthetic_total": 572,
            "held_out_correct": 131,
            "held_out_total": 143,
            "flagged": 10,
            "avg_seconds": 7.2,
            "by_method": _topics({"rule": (208, 208), "llm": (512, 456)}),
            "per_topic": _topics(
                {
                    "Orders": (155, 154),
                    "Refunds": (133, 124),
                    "Billing": (101, 101),
                    "Complaints": (96, 96),
                    "Sales": (94, 94),
                    "Delivery": (96, 65),
                    "Other": (45, 30),
                }
            ),
            "confusion": _mistakes(
                [
                    ("Delivery", "Complaints", 31),
                    ("Refunds", "Complaints", 9),
                    ("Other", "Complaints", 5),
                    ("Other", "Delivery", 5),
                    ("Other", "Sales", 4),
                    ("Orders", "Sales", 1),
                    ("Other", "Orders", 1),
                ]
            ),
        },
    ),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", default="Demo Retail", help="the tenant's name")
    args = parser.parse_args(argv)
    settings = get_settings()
    with create_engine(settings.migration_database_url.get_secret_value()).connect() as owner:
        tenant: UUID | None = owner.execute(
            text("select id from tenants where name = :n"), {"n": args.tenant}
        ).scalar()
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    inserted = 0
    with tenant_session(make_engine(), tenant) as session:
        for created_at, counts in RUNS:
            inserted += save_backfill_run(session, {"tenant_id": tenant, **counts}, created_at)
    print(f"inserted {inserted}, skipped {len(RUNS) - inserted}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
