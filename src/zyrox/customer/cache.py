"""A small in-process cache for customer lookups (ADR-0023 item 4): 5 minutes, per process.

The key is a hash of tenant, source, kind and value, so the raw email, phone or order id is never
held as a key and one tenant can never read another's entry. A failed load caches nothing, and an
expired entry is dropped before the load, so old data is never served when the system is down.
"""

import hashlib
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any
from uuid import UUID


class TtlCache:
    def __init__(
        self,
        ttl_s: float = 300,
        max_entries: int = 2000,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_s
        self._max = max_entries
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._items)

    def __bool__(self) -> bool:
        return True  # an empty cache is still a cache (so `cache or other` keeps it)

    @staticmethod
    def _key(tenant_id: UUID, source_id: UUID, kind: str, value: str) -> str:
        raw = f"{tenant_id}\x1f{source_id}\x1f{kind}\x1f{value}".encode()
        return hashlib.sha256(raw).hexdigest()

    def get_or_load(
        self,
        tenant_id: UUID,
        source_id: UUID,
        kind: str,
        value: str,
        loader: Callable[[], Any],
    ) -> Any:
        key = self._key(tenant_id, source_id, kind, value)
        now = self._clock()
        with self._lock:
            held = self._items.get(key)
            if held is not None:
                if now - held[0] < self._ttl:
                    return held[1]
                del self._items[key]
        result = loader()  # an error here propagates and nothing is stored
        with self._lock:
            self._items[key] = (self._clock(), result)
            self._items.move_to_end(key)
            while len(self._items) > self._max:
                self._items.popitem(last=False)
        return result
