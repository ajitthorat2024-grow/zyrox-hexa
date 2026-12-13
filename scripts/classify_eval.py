"""Score the classifier against your own labels: `python -m scripts.classify_eval`.

Label messages in the Inbox (Change topic, or "Topic is correct"). This script re-runs the
classifier on every labelled message with the current prompt and model, then prints accuracy, a
confusion table and the average seconds per message. Counts and topic names only: no mail text.
`--stored` scores what the AI said the first time instead, without calling the model.
`--no-fast` skips the fast ML tier, so every mail not settled by a rule goes to the model.
"""

import argparse
import sys

from sqlalchemy import create_engine, text

from zyrox.classify.evaluation import evaluate, format_report
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine, tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.llm import get_client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", default="Acme Retail", help="the tenant's name")
    parser.add_argument("--stored", action="store_true", help="score the first AI answers")
    parser.add_argument("--no-fast", action="store_true", help="do not use the fast ML tier")
    parser.add_argument(
        "--only-method",
        choices=["llm", "rule", "ml"],
        help="score only mail the AI first answered with this tier (a partial run)",
    )
    parser.add_argument("--sample", type=int, help="score a random N labelled messages (partial)")
    parser.add_argument("--seed", type=int, default=0, help="seed for --sample")
    args = parser.parse_args(argv)
    settings = get_settings()
    with create_engine(settings.migration_database_url.get_secret_value()).connect() as owner:
        tenant = owner.execute(
            text("select id from tenants where name = :n"), {"n": args.tenant}
        ).scalar()
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    print(f"mode={settings.llm_mode} model={settings.llm_model}")
    report = evaluate(
        make_engine(),
        ObjectStore.from_settings(settings),
        get_client(settings),
        tenant,
        stored=args.stored,
        use_fast=not args.no_fast,
        only_method=args.only_method,
        sample=args.sample,
        seed=args.seed,
    )
    if not report.labelled:
        print("No labelled messages yet. Label some in the Inbox first.")
        return 1
    print(format_report(report))
    if report.partial:
        print("partial run: the headline number was not saved.")
        return 0
    # Keep the headline number (counts only) so the AI Health page and Grafana can show it.
    with tenant_session(make_engine(), tenant) as session:
        session.execute(
            text("insert into eval_runs (tenant_id, labelled, accuracy) values (:t, :n, :a)"),
            {"t": tenant, "n": report.labelled, "a": report.accuracy},
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
