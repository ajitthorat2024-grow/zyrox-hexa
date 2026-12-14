"""The `customer_link` job: find which customer record a mail belongs to (ADR-0023).

Runs after classify, only for tenants with an `active` customer source. It stores one
`customer_links` row (ids, method and the ownership flag, nothing from the customer) and one
`customer.linked` audit event. A message already linked, including as `none`, is not asked about
again. If the customer system cannot be reached the job waits and tries again: it never stores
`none` for a system that did not answer, and never uses old data. Customer values, the sender
address and mail text are never logged or put in the job or audit event.
"""

import json
import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from zyrox.classify.entities import Entity
from zyrox.common.audit import record_system_event
from zyrox.common.storage import ObjectStore
from zyrox.compose.service import COMPOSE_INTENTS
from zyrox.customer.cache import TtlCache
from zyrox.customer.connector import (
    CustomerConnector,
    CustomerRecord,
    OrderRecord,
    SourceConfig,
    open_connector,
)
from zyrox.customer.resolver import resolve
from zyrox.queue import Handler, Job, PermanentError, enqueue
from zyrox.queue.jobs import DeferredError

KIND = "customer_link"
RETRY_DELAY = timedelta(minutes=5)

log = logging.getLogger("zyrox.customer")
_shared_cache = TtlCache()


class _CachedConnector:
    """The lookups of one connector, answered from the cache when fresh (5 minutes)."""

    def __init__(
        self, inner: CustomerConnector, cache: TtlCache, tenant_id: UUID, source_id: UUID
    ) -> None:
        self._inner, self._cache = inner, cache
        self._tenant, self._source = tenant_id, source_id

    def _get(self, kind: str, value: str, loader: Callable[[], Any]) -> Any:
        return self._cache.get_or_load(self._tenant, self._source, kind, value, loader)

    def find_by_email(self, email: str) -> list[CustomerRecord]:
        found: list[CustomerRecord] = self._get(
            "email", email.lower(), lambda: self._inner.find_by_email(email)
        )
        return found

    def find_by_phone(self, phone: str) -> list[CustomerRecord]:
        found: list[CustomerRecord] = self._get(
            "phone", phone, lambda: self._inner.find_by_phone(phone)
        )
        return found

    def find_by_order(self, order_id: str) -> tuple[CustomerRecord, OrderRecord] | None:
        found: tuple[CustomerRecord, OrderRecord] | None = self._get(
            "order", order_id, lambda: self._inner.find_by_order(order_id)
        )
        return found

    def orders_for(self, ref: str) -> list[OrderRecord]:
        return self._inner.orders_for(ref)

    def refunds_for_order(self, order_id: str) -> list[Any]:
        return self._inner.refunds_for_order(order_id)

    def customer_count(self) -> int:
        return self._inner.customer_count()

    def prove_read_only(self) -> None:
        self._inner.prove_read_only()

    def close(self) -> None:
        self._inner.close()


def make_handler(
    engine: Engine,
    store: ObjectStore,
    *,
    opener: Callable[[SourceConfig], CustomerConnector] = open_connector,
    cache: TtlCache | None = None,
) -> Handler:
    shared = cache if cache is not None else _shared_cache

    def handle(session: Session, job: Job) -> None:
        message_id = UUID(str(job.payload["message_id"]))
        row = session.execute(
            text(
                "select m.from_addr, m.text_ref, c.entities, c.intent, l.message_id as linked"
                " from inbound_messages m"
                " left join classifications c on c.inbound_message_id = m.id"
                " left join customer_links l on l.message_id = m.id"
                " where m.id = :i"
            ),
            {"i": message_id},
        ).one_or_none()
        if row is None:
            raise PermanentError("the message no longer exists")
        if row.linked is not None:
            return  # already linked (also as "none"): not asked again
        source = session.execute(
            text(
                "select id, type, secret_ref, mapping from customer_sources"
                " where status = 'active' order by created_at limit 1"
            )
        ).one_or_none()
        if source is None:
            return  # no active source: nothing to do, nothing written
        body = ""
        if row.text_ref:
            body = str(json.loads(store.get(row.text_ref)).get("reply", ""))
        entities = [
            Entity(str(e["type"]), str(e["value"]))
            for e in (row.entities or [])
            if isinstance(e, dict) and "type" in e and "value" in e
        ]
        config = SourceConfig(
            type=source.type, secret_ref=source.secret_ref, mapping=source.mapping
        )
        connector: CustomerConnector | None = None
        try:
            connector = _CachedConnector(opener(config), shared, job.tenant_id, source.id)
            match = resolve(
                connector, sender_email=str(row.from_addr), entities=entities, body=body
            )
        except Exception as error:
            # Unreachable, timed out, secret missing: wait and retry. Never store "none".
            log.warning("customer_link_deferred id=%s error=%s", message_id, type(error).__name__)
            raise DeferredError(RETRY_DELAY) from error
        finally:
            if connector is not None:
                connector.close()
        session.execute(
            text(
                "insert into customer_links (message_id, tenant_id, customer_source_id,"
                " customer_ref, match_method, owner_verified) values (:m, :t, :s, :r, :x, :v)"
                " on conflict (message_id) do nothing"
            ),
            {
                "m": message_id,
                "t": job.tenant_id,
                "s": source.id,
                "r": match.ref,
                "x": match.method,
                "v": match.owner_verified,
            },
        )
        record_system_event(
            session,
            job.tenant_id,
            "customer.linked",
            "ok" if match.method != "none" else "no_match",
            "inbound_message",
            str(message_id),
            {
                "customer_source_id": str(source.id),
                "method": match.method,
                "owner_verified": match.owner_verified,
            },
        )
        if match.owner_verified and row.intent in COMPOSE_INTENTS:
            enqueue(session, "compose", {"message_id": str(message_id)}, dedupe_key=str(message_id))
        log.info("customer_linked id=%s method=%s", message_id, match.method)

    return handle
