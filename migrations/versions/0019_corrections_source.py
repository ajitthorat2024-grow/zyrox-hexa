"""Where a label came from: people, or the invented demo dataset (ADR-0019).

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-11
"""

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | None = None
depends_on: str | None = None

# ops_stats() counted every correction; invented labels must not count as changes by people.
OPS_STATS_HUMAN_ONLY = """
create or replace function ops_stats()
returns table (
  classified_total bigint, auto_total bigint, person_total bigint, corrections_total bigint,
  queue_depth bigint, queue_oldest_age_seconds double precision,
  calls_15m bigint, errors_15m bigint,
  latency_p50_ms double precision, latency_p95_ms double precision,
  eval_accuracy double precision, eval_labelled bigint
)
language sql stable security definer set search_path = public, pg_temp
as $$
  select
    (select count(*) from classifications),
    (select count(*) from classifications where not needs_person),
    (select count(*) from classifications where needs_person),
    (select count(*) from corrections where old_value <> new_value and source = 'human'),
    (select count(*) from jobs where status = 'pending'),
    (select coalesce(extract(epoch from now() - min(run_after)), 0)
       from jobs where status = 'pending' and run_after <= now()),
    (select count(*) from llm_calls where created_at > now() - interval '15 minutes'),
    (select count(*) from llm_calls
       where created_at > now() - interval '15 minutes' and result <> 'ok'),
    (select percentile_cont(0.5) within group (order by latency_ms) from llm_calls
       where created_at > now() - interval '15 minutes' and result = 'ok'),
    (select percentile_cont(0.95) within group (order by latency_ms) from llm_calls
       where created_at > now() - interval '15 minutes' and result = 'ok'),
    (select accuracy from eval_runs order by created_at desc limit 1),
    (select labelled from eval_runs order by created_at desc limit 1)
$$
"""

OPS_STATS_BEFORE = """
create or replace function ops_stats()
returns table (
  classified_total bigint, auto_total bigint, person_total bigint, corrections_total bigint,
  queue_depth bigint, queue_oldest_age_seconds double precision,
  calls_15m bigint, errors_15m bigint,
  latency_p50_ms double precision, latency_p95_ms double precision,
  eval_accuracy double precision, eval_labelled bigint
)
language sql stable security definer set search_path = public, pg_temp
as $$
  select
    (select count(*) from classifications),
    (select count(*) from classifications where not needs_person),
    (select count(*) from classifications where needs_person),
    (select count(*) from corrections where old_value <> new_value),
    (select count(*) from jobs where status = 'pending'),
    (select coalesce(extract(epoch from now() - min(run_after)), 0)
       from jobs where status = 'pending' and run_after <= now()),
    (select count(*) from llm_calls where created_at > now() - interval '15 minutes'),
    (select count(*) from llm_calls
       where created_at > now() - interval '15 minutes' and result <> 'ok'),
    (select percentile_cont(0.5) within group (order by latency_ms) from llm_calls
       where created_at > now() - interval '15 minutes' and result = 'ok'),
    (select percentile_cont(0.95) within group (order by latency_ms) from llm_calls
       where created_at > now() - interval '15 minutes' and result = 'ok'),
    (select accuracy from eval_runs order by created_at desc limit 1),
    (select labelled from eval_runs order by created_at desc limit 1)
$$
"""


def upgrade() -> None:
    op.execute(
        "alter table corrections add column source text not null default 'human'"
        " check (source in ('human', 'synthetic', 'synthetic_eval'))"
    )
    # Invented labels have no person behind them; a human row still needs one.
    op.execute("alter table corrections alter column user_id drop not null")
    op.execute(
        "alter table corrections add constraint corrections_human_has_user"
        " check (source <> 'human' or user_id is not null)"
    )
    op.execute(OPS_STATS_HUMAN_ONLY)


def downgrade() -> None:
    op.execute(OPS_STATS_BEFORE)
    op.execute("delete from corrections where source <> 'human'")
    op.execute("alter table corrections drop constraint corrections_human_has_user")
    op.execute("alter table corrections drop column source")
    op.execute("alter table corrections alter column user_id set not null")
