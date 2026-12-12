"""Seeding helpers for the re-classify tests (SYN-FIX-b). Invented ids only, no mail text."""

import json
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from tests.integration.fast_helpers import add_message

UNREACHABLE_REASON = "The AI model could not be reached"


def classify_with_flags(
    owner: Engine,
    tenant: UUID,
    message: UUID,
    *,
    flags: list[str],
    reason: str = "",
    topic: str = "Other",
    needs_person: bool = True,
) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " confidence, method, needs_person, reason, flags) values (:t, :m, :topic,"
                " 'OTHER', 0.5, 'llm', :np, :r, cast(:f as jsonb))"
            ),
            {
                "t": tenant,
                "m": message,
                "topic": topic,
                "np": needs_person,
                "r": reason,
                "f": json.dumps(flags),
            },
        )


def add_unreachable(owner: Engine, tenant: UUID, account: UUID) -> UUID:
    message = add_message(owner, tenant, account)
    classify_with_flags(
        owner,
        tenant,
        message,
        flags=["model_unavailable"],
        reason=UNREACHABLE_REASON,
    )
    return message


def add_good(owner: Engine, tenant: UUID, account: UUID) -> UUID:
    message = add_message(owner, tenant, account)
    classify_with_flags(
        owner,
        tenant,
        message,
        flags=[],
        reason="Parcel has not arrived",
        topic="Delivery",
        needs_person=False,
    )
    return message


def add_job(
    owner: Engine, tenant: UUID, message: UUID, status: str, kind: str = "classify"
) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into jobs (tenant_id, kind, payload, dedupe_key, status)"
                " values (:t, :k, jsonb_build_object('message_id', cast(:m as text)), :m, :s)"
            ),
            {"t": tenant, "k": kind, "m": str(message), "s": status},
        )


def classify_jobs(owner: Engine, message: UUID, *, live_only: bool = False) -> list[str]:
    with owner.connect() as c:
        rows = c.execute(
            text(
                "select status from jobs where kind = 'classify' and payload->>'message_id' = :m"
                " and (not :live or status in ('pending', 'running')) order by id"
            ),
            {"m": str(message), "live": live_only},
        )
        return [str(r[0]) for r in rows]


def has_classification(owner: Engine, message: UUID) -> bool:
    with owner.connect() as c:
        return bool(
            c.execute(
                text("select count(*) from classifications where inbound_message_id = :m"),
                {"m": message},
            ).scalar_one()
        )


def all_jobs_count(owner: Engine, tenant: UUID) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text("select count(*) from jobs where tenant_id = :t"), {"t": tenant}
            ).scalar_one()
        )


def rename_tenant(owner: Engine, tenant: UUID) -> str:
    name = f"Reclassify Co {uuid4().hex[:8]}"
    with owner.begin() as c:
        c.execute(text("update tenants set name = :n where id = :t"), {"n": name, "t": tenant})
    return name


def clean(owner: Engine, tenants: list[UUID]) -> None:
    with owner.begin() as c:
        for tenant in tenants:
            for table in (
                "jobs",
                "corrections",
                "classifications",
                "inbound_messages",
                "channel_accounts",
            ):
                c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})  # noqa: S608
