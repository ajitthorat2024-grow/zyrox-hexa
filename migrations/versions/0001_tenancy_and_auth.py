"""Tenancy, users, sessions, settings and the audit trail (ADR-0003).

Revision ID: 0001
Revises:
Create Date: 2026-12-03
"""

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(
        """
        create table tenants (
          id uuid primary key default gen_random_uuid(),
          name text not null,
          plan text not null default 'starter',
          created_at timestamptz not null default now(),
          updated_at timestamptz not null default now()
        )
        """
    )
    op.execute(
        """
        create table users (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          email text not null,
          name text not null,
          role text not null
            check (role in ('admin', 'supervisor', 'agent', 'reviewer', 'ml_lead')),
          status text not null default 'active'
            check (status in ('invited', 'active', 'disabled')),
          password_hash text,
          google_sub text,
          mfa_secret_enc bytea,
          mfa_enabled boolean not null default false,
          mfa_last_step bigint,
          failed_logins int not null default 0,
          locked_until timestamptz,
          last_login_at timestamptz,
          created_at timestamptz not null default now(),
          updated_at timestamptz not null default now()
        )
        """
    )
    op.execute("create unique index users_email_key on users (lower(email))")
    op.execute(
        "create unique index users_google_sub_key on users (google_sub)"
        " where google_sub is not null"
    )
    op.execute("create index users_tenant_idx on users (tenant_id)")

    op.execute(
        """
        create table user_sessions (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          user_id uuid not null references users(id),
          refresh_hash text not null unique,
          mfa_passed boolean not null default false,
          device text,
          expires_at timestamptz not null,
          revoked_at timestamptz,
          created_at timestamptz not null default now()
        )
        """
    )
    op.execute("create index user_sessions_user_idx on user_sessions (tenant_id, user_id)")

    op.execute(
        """
        create table tenant_settings (
          tenant_id uuid primary key references tenants(id),
          auto_reply_paused boolean not null default false,
          max_auto_replies_per_hour int not null default 600,
          retention_days int not null default 365,
          updated_by uuid references users(id),
          updated_at timestamptz not null default now()
        )
        """
    )

    op.execute(
        """
        create table audit_events (
          id bigint generated always as identity primary key,
          tenant_id uuid not null references tenants(id),
          at timestamptz not null default now(),
          actor_kind text not null check (actor_kind in ('user', 'system', 'ai')),
          actor_user_id uuid references users(id),
          action text not null,
          gate text,
          result text not null,
          subject_type text,
          subject_id text,
          trace_id text,
          detail jsonb not null default '{}'::jsonb
        )
        """
    )
    op.execute("create index audit_events_tenant_at_idx on audit_events (tenant_id, at desc)")
    op.execute("create index audit_events_trace_idx on audit_events (tenant_id, trace_id)")
    # Append-only: the app can add and read history, never change it.
    op.execute("revoke update, delete, truncate on audit_events from app")

    op.execute("alter table users enable row level security")
    op.execute(
        """
        create policy tenant_isolation on users
          using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
          with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
        """
    )
    op.execute("alter table user_sessions enable row level security")
    op.execute(
        """
        create policy tenant_isolation on user_sessions
          using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
          with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
        """
    )
    op.execute("alter table tenant_settings enable row level security")
    op.execute(
        """
        create policy tenant_isolation on tenant_settings
          using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
          with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
        """
    )
    op.execute("alter table audit_events enable row level security")
    op.execute(
        """
        create policy tenant_isolation on audit_events
          using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
          with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
        """
    )
    op.execute("alter table tenants enable row level security")
    op.execute(
        """
        create policy tenant_isolation on tenants
          using (id = nullif(current_setting('app.tenant_id', true), '')::uuid)
          with check (id = nullif(current_setting('app.tenant_id', true), '')::uuid)
        """
    )

    # Sign-in looks a user up by email before any tenant is known. This is the one controlled way
    # across tenants: it runs as the migration role and returns a single user's sign-in fields.
    op.execute(
        """
        create function auth_find_user(p_email text)
        returns table (
          id uuid, tenant_id uuid, role text, status text, password_hash text,
          mfa_secret_enc bytea, mfa_enabled boolean, mfa_last_step bigint,
          failed_logins int, locked_until timestamptz
        )
        language sql stable security definer set search_path = public, pg_temp
        as $$
          select u.id, u.tenant_id, u.role, u.status, u.password_hash,
                 u.mfa_secret_enc, u.mfa_enabled, u.mfa_last_step,
                 u.failed_logins, u.locked_until
          from users u where lower(u.email) = lower(p_email)
        $$
        """
    )
    op.execute("revoke all on function auth_find_user(text) from public")
    op.execute("grant execute on function auth_find_user(text) to app")


def downgrade() -> None:
    op.execute("drop function if exists auth_find_user(text)")
    op.execute("drop table if exists audit_events cascade")
    op.execute("drop table if exists tenant_settings cascade")
    op.execute("drop table if exists user_sessions cascade")
    op.execute("drop table if exists users cascade")
    op.execute("drop table if exists tenants cascade")
