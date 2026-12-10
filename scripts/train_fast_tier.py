"""Train a tenant's fast ML model: `python -m scripts.train_fast_tier --tenant ID --mailbox TYPE`.

Prints counts and topic names only, never mail text. Local development only.
"""

import argparse
import sys
from uuid import UUID

from zyrox.classify.fast import MIN_LABELS, train
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True, type=UUID, help="the tenant's id")
    parser.add_argument("--mailbox", required=True, choices=("company", "personal"))
    args = parser.parse_args(argv)
    if get_settings().environment != "local":
        print("Refusing: this is a local development tool.", file=sys.stderr)
        return 1
    engine = make_engine()
    try:
        report = train(engine, args.tenant, args.mailbox)
    finally:
        engine.dispose()
    print(f"labelled {report.labelled} of {MIN_LABELS} needed; version {report.version}")
    print(
        f"active {report.active}; accuracy {report.accuracy:.3f}; threshold {report.threshold:.2f}"
    )
    print(f"reason: {report.reason}")
    for topic, count in report.topics.items():
        print(f"  {topic}: {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
