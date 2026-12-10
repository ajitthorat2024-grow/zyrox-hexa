"""AI observability: llm_calls (no mail text), eval_runs, and cross-tenant counts for metrics.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-10
"""

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | None = None
depends_on: str | None = None

OPS_STATS = """
create function ops_stats()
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
    # Numbers and names only: a row never holds mail text, a prompt or an answer. Rows older than
    # the tenant's retention window are deleted by the daily purge (ADR-0010, ADR-0017).
    op.execute(
        """
        create table llm_calls (
          id bigint generated always as identity primary key,
          tenant_id uuid not null references tenants(id),
          mailbox_type text not null check (mailbox_type in ('company', 'personal')),
          prompt_id text not null,
          prompt_version int not null,
          model text not null,
          latency_ms int not null check (latency_ms >= 0),
          tokens_in int not null default 0,
          tokens_out int not null default 0,
          agreement smallint check (agreement between 1 and 3),
          result text not null check (result in ('ok', 'invalid', 'unavailable')),
          error text,
          retries smallint not null default 0,
          created_at timestamptz not null default now()
        )
        """
    )
    op.execute("create index llm_calls_recent_idx on llm_calls (tenant_id, created_at desc)")
    op.execute("create index llm_calls_time_idx on llm_calls (created_at)")
    op.execute(
        """
        create table eval_runs (
          id bigint generated always as identity primary key,
          tenant_id uuid not null references tenants(id),
          labelled int not null,
          accuracy double precision not null check (accuracy between 0 and 1),
          created_at timestamptz not null default now()
        )
        """
    )
    op.execute("alter table llm_calls enable row level security")
    op.execute("alter table eval_runs enable row level security")
    op.execute(
        "create policy tenant_isolation on llm_calls"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )
    op.execute(
        "create policy tenant_isolation on eval_runs"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )
    op.execute(OPS_STATS)
    op.execute("revoke all on function ops_stats() from public")
    op.execute("grant execute on function ops_stats() to app")


def downgrade() -> None:
    op.execute("drop function if exists ops_stats()")
    op.execute("drop table if exists eval_runs")
    op.execute("drop table if exists llm_calls")
