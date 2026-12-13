"""M4.5b: the in-process 5-minute customer cache (ADR-0023 item 4).

Interface assumed (the coder must match, or tell QA): `zyrox.customer.cache.TtlCache(ttl_s=300,
max_entries=2000, *, clock=time.monotonic)` with `get_or_load(tenant_id, source_id, kind, value,
loader)` (loader is a zero-argument callable) and `len(cache)`. A loader that raises is not cached.
"""

from uuid import UUID, uuid4

import pytest

from zyrox.customer.cache import TtlCache

TENANT_A, TENANT_B = uuid4(), uuid4()
SOURCE = uuid4()


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Loader:
    def __init__(self, result: object = "record") -> None:
        self.result = result
        self.calls = 0

    def __call__(self) -> object:
        self.calls += 1
        return self.result


def make() -> tuple[TtlCache, Clock]:
    clock = Clock()
    return TtlCache(ttl_s=300, max_entries=2000, clock=clock), clock


def get(
    cache: TtlCache, loader: Loader, *, tenant: UUID = TENANT_A, value: str = "a@x.test"
) -> object:
    return cache.get_or_load(tenant, SOURCE, "email", value, loader)


def test_the_defaults_are_five_minutes_and_two_thousand_entries() -> None:
    import inspect

    params = inspect.signature(TtlCache).parameters
    assert params["ttl_s"].default == 300
    assert params["max_entries"].default == 2000


def test_a_second_identical_lookup_inside_five_minutes_is_served_without_loading() -> None:
    cache, clock = make()
    loader = Loader("first")
    assert get(cache, loader) == "first"
    clock.now += 299
    loader.result = "changed"
    assert get(cache, loader) == "first"
    assert loader.calls == 1


def test_after_five_minutes_the_entry_is_loaded_again() -> None:
    cache, clock = make()
    loader = Loader("old")
    get(cache, loader)
    clock.now += 301
    loader.result = "new"
    assert get(cache, loader) == "new"
    assert loader.calls == 2


def test_an_expired_entry_is_never_served_when_the_customer_system_is_down() -> None:
    cache, clock = make()
    get(cache, Loader("old"))
    clock.now += 301

    def down() -> object:
        raise ConnectionError("customer system unreachable")

    with pytest.raises(ConnectionError):
        cache.get_or_load(TENANT_A, SOURCE, "email", "a@x.test", down)


def test_a_failed_load_is_not_cached() -> None:
    cache, _ = make()
    calls = {"n": 0}

    def flaky() -> object:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("down")
        return "ok"

    with pytest.raises(ConnectionError):
        cache.get_or_load(TENANT_A, SOURCE, "email", "a@x.test", flaky)
    assert cache.get_or_load(TENANT_A, SOURCE, "email", "a@x.test", flaky) == "ok"
    assert calls["n"] == 2


def test_an_empty_result_is_cached_too() -> None:
    cache, _ = make()
    loader = Loader([])
    get(cache, loader)
    get(cache, loader)
    assert loader.calls == 1


def test_another_tenant_never_gets_a_cached_entry_of_this_one() -> None:
    cache, _ = make()
    mine, theirs = Loader("tenant A record"), Loader("tenant B record")
    assert get(cache, mine, tenant=TENANT_A) == "tenant A record"
    assert get(cache, theirs, tenant=TENANT_B) == "tenant B record"
    assert theirs.calls == 1


def test_another_source_kind_or_value_is_a_different_entry() -> None:
    cache, _ = make()
    loader = Loader()
    cache.get_or_load(TENANT_A, SOURCE, "email", "a@x.test", loader)
    cache.get_or_load(TENANT_A, uuid4(), "email", "a@x.test", loader)
    cache.get_or_load(TENANT_A, SOURCE, "phone", "a@x.test", loader)
    cache.get_or_load(TENANT_A, SOURCE, "email", "b@x.test", loader)
    assert loader.calls == 4


def test_the_cache_is_per_process_object_not_shared_between_instances() -> None:
    one, _ = make()
    two, _ = make()
    loader = Loader()
    get(one, loader)
    get(two, loader)
    assert loader.calls == 2


def test_the_key_holds_a_hash_not_the_raw_lookup_value() -> None:
    cache, _ = make()
    secret = "ravi.private@example.test"  # noqa: S105  (an address, not a secret)
    get(cache, Loader("x"), value=secret)
    held = repr(vars(cache)) + repr(cache)
    assert secret not in held
    assert "ravi.private" not in held


def test_the_cache_is_bounded() -> None:
    clock = Clock()
    cache = TtlCache(ttl_s=300, max_entries=3, clock=clock)
    for n in range(10):
        get(cache, Loader(n), value=f"user{n}@x.test")
    assert len(cache) <= 3


def test_the_newest_entry_survives_when_the_cache_is_full() -> None:
    clock = Clock()
    cache = TtlCache(ttl_s=300, max_entries=3, clock=clock)
    for n in range(10):
        get(cache, Loader(n), value=f"user{n}@x.test")
    loader = Loader("again")
    assert get(cache, loader, value="user9@x.test") == 9
    assert loader.calls == 0
