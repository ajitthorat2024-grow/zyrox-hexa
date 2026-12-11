"""Seeding helpers for the fast ML tier tests (M4.4a). Invented data only, numbers not mail."""

import random
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

DIMENSIONS = 1024


def cluster_vector(index: int, rng: random.Random, sigma: float = 0.05) -> list[float]:
    """A vector near the centre of topic number `index`: well separated from other topics."""
    vector = [rng.gauss(0.0, sigma) for _ in range(DIMENSIONS)]
    for position in range(index * 4, index * 4 + 4):
        vector[position] += 5.0
    return vector


def noise_vector(rng: random.Random) -> list[float]:
    """A vector that carries no information about any topic."""
    return [rng.gauss(0.0, 1.0) for _ in range(DIMENSIONS)]


def literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{x:.5f}" for x in vector) + "]"


def add_account(owner: Engine, tenant: UUID, mailbox_type: str = "company") -> UUID:
    with owner.begin() as c:
        return c.execute(  # type: ignore[no-any-return]  # SQLAlchemy result is untyped
            text(
                "insert into channel_accounts (tenant_id, type, address, mailbox_type)"
                " values (:t, 'rest', :a, :m) returning id"
            ),
            {"t": tenant, "a": f"in-{uuid4().hex[:8]}@fast.test", "m": mailbox_type},
        ).scalar_one()


def add_message(owner: Engine, tenant: UUID, account: UUID) -> UUID:
    message = uuid4()
    with owner.begin() as c:
        c.execute(
            text(
                "insert into inbound_messages (id, tenant_id, channel_account_id, external_id,"
                " from_addr, subject, received_at, raw_ref, sha256, size_bytes, trace_id, state)"
                " values (:m, :t, :a, :x, 'sender@example.test', 'Invented subject', now(),"
                " :r, :h, 1, 'tr', 'ready')"
            ),
            {
                "m": message,
                "t": tenant,
                "a": account,
                "x": uuid4().hex,
                "r": f"raw/{uuid4().hex}",
                "h": uuid4().hex,
            },
        )
    return message


def add_embedding(owner: Engine, tenant: UUID, message: UUID, vector: list[float]) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into email_embeddings (message_id, tenant_id, model, embedding)"
                " values (:m, :t, 'bge-m3', cast(:v as vector))"
            ),
            {"m": message, "t": tenant, "v": literal(vector)},
        )


def label(
    owner: Engine,
    tenant: UUID,
    user: UUID,
    message: UUID,
    topic: str,
    *,
    action_level: str | None = None,
    when: str = "now()",
) -> None:
    """The AI said 'Other'; a person corrected it to `topic` (a label for training)."""
    with owner.begin() as c:
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " confidence, method, action_level) values (:t, :m, :topic, 'GENERAL', 0.9,"
                " 'llm', :lvl) on conflict (inbound_message_id) do nothing"
            ),
            {"t": tenant, "m": message, "topic": topic, "lvl": action_level},
        )
        c.execute(
            text(
                "insert into corrections (tenant_id, inbound_message_id, user_id, field,"  # noqa: S608 (fixed test SQL)
                " old_value, new_value, reason, created_at) values (:t, :m, :u, 'topic',"
                " 'Zz_old', :topic, 'invented reason', " + when + ")"
            ),
            {"t": tenant, "m": message, "u": user, "topic": topic},
        )


def user_of(owner: Engine, tenant: UUID) -> UUID:
    with owner.connect() as c:
        return c.execute(  # type: ignore[no-any-return]  # SQLAlchemy result is untyped
            text("select id from users where tenant_id = :t limit 1"), {"t": tenant}
        ).scalar_one()


def seed(
    owner: Engine,
    tenant: UUID,
    counts: dict[str, int],
    *,
    mailbox_type: str = "company",
    account: UUID | None = None,
    noisy: bool = False,
    action_needed: frozenset[str] = frozenset(),
    seed_value: int = 7,
) -> list[UUID]:
    """Create labelled, embedded messages: `counts` maps topic name to how many."""
    rng = random.Random(seed_value)  # noqa: S311 (test data, not security)
    acct = account or add_account(owner, tenant, mailbox_type)
    user = user_of(owner, tenant)
    made: list[UUID] = []
    for index, (topic, n) in enumerate(counts.items()):
        for _ in range(n):
            message = add_message(owner, tenant, acct)
            vector = noise_vector(rng) if noisy else cluster_vector(index, rng)
            add_embedding(owner, tenant, message, vector)
            label(
                owner,
                tenant,
                user,
                message,
                topic,
                action_level="action_needed" if topic in action_needed else "info_only",
            )
            made.append(message)
    return made


def models(owner: Engine, tenant: UUID) -> list[object]:
    with owner.connect() as c:
        return list(
            c.execute(
                text("select * from fast_models where tenant_id = :t order by version"),
                {"t": tenant},
            ).all()
        )
