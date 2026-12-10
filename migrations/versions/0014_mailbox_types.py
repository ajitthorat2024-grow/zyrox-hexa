"""Personal and company mailboxes: the type, per-type topics, action level and agreement (ADR-0016).

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-10
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | None = None
depends_on: str | None = None

# Names only the personal set uses. A tenant switched to the old "demo" set by hand keeps them.
PERSONAL_ONLY = (
    "Job alert",
    "Bank/transaction",
    "Order/delivery",
    "Newsletter/promo",
    "Account/security",
    "Personal/needs reply",
)
COMPANY_ONLY = ("Refunds", "Orders", "Delivery", "Billing", "Complaints", "Sales")


def upgrade() -> None:
    op.execute(
        "alter table channel_accounts add column mailbox_type text not null default 'company'"
        " check (mailbox_type in ('company', 'personal'))"
    )
    op.execute(
        "alter table topics add column mailbox_type text not null default 'company'"
        " check (mailbox_type in ('company', 'personal'))"
    )
    op.execute("alter table topics drop constraint if exists topics_tenant_id_name_key")
    op.execute("create unique index topics_set_name_key on topics (tenant_id, mailbox_type, name)")
    for sql, names in (
        ("update topics set mailbox_type = 'personal' where name in :names", PERSONAL_ONLY),
        ("update topics set active = true where name in :names", COMPANY_ONLY),
    ):
        op.get_bind().execute(
            sa.text(sql).bindparams(sa.bindparam("names", expanding=True)),
            {"names": list(names)},
        )
    op.execute(
        """
        alter table classifications
          add column action_level text
            check (action_level in ('action_needed', 'info_only', 'promotional')),
          add column agreement smallint check (agreement between 1 and 3)
        """
    )


def downgrade() -> None:
    op.execute("alter table classifications drop column agreement, drop column action_level")
    op.execute("drop index if exists topics_set_name_key")
    op.execute("delete from topics where mailbox_type = 'personal'")
    op.execute(
        "alter table topics add constraint topics_tenant_id_name_key unique (tenant_id, name)"
    )
    op.execute("alter table topics drop column mailbox_type")
    op.execute("alter table channel_accounts drop column mailbox_type")
