"""Eval run history: counts per source, topic and method on every saved run (ADR-0022).

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-13
"""

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | None = None
depends_on: str | None = None

COLUMNS = [
    "model",
    "prompt_version",
    "human_correct",
    "human_total",
    "synthetic_correct",
    "synthetic_total",
    "held_out_correct",
    "held_out_total",
    "flagged",
    "avg_seconds",
    "by_method",
    "per_topic",
    "confusion",
    "source",
]


def upgrade() -> None:
    # Additive only: old rows keep nulls and zero counts. Topic names and numbers, never mail text.
    op.execute(
        """
        alter table eval_runs
          add column model text,
          add column prompt_version int,
          add column human_correct int not null default 0,
          add column human_total int not null default 0,
          add column synthetic_correct int not null default 0,
          add column synthetic_total int not null default 0,
          add column held_out_correct int not null default 0,
          add column held_out_total int not null default 0,
          add column flagged int not null default 0,
          add column avg_seconds double precision,
          add column by_method jsonb not null default '{}',
          add column per_topic jsonb not null default '{}',
          add column confusion jsonb not null default '[]',
          add column source text not null default 'live'
            check (source in ('live', 'backfill')),
          add constraint eval_runs_counts_ok check (
            human_correct <= human_total and synthetic_correct <= synthetic_total
            and held_out_correct <= held_out_total)
        """
    )
    op.execute(
        "create unique index eval_runs_backfill_uq on eval_runs (tenant_id, created_at)"
        " where source = 'backfill'"
    )


def downgrade() -> None:
    op.execute("drop index eval_runs_backfill_uq")
    op.execute("alter table eval_runs drop constraint eval_runs_counts_ok")
    for column in COLUMNS:
        op.drop_column("eval_runs", column)
