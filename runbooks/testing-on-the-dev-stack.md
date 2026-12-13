# Testing on the dev stack

You can run tests, and `uv run python -m scripts.run_gates --full`, while `make worker` and `make api` keep running. Tests never use the dev database or bucket.

## What is redirected

When you run pytest on your laptop (the `CI` variable is not set), `tests/conftest.py` points the run at:

| Dev | Tests |
| --- | --- |
| database `platform` | database `platform_test` (same Postgres server, same roles) |
| bucket `zyrox-local` | bucket `zyrox-test` (the `store` fixture uses a random `test-<hex>` bucket) |
| Valkey index 0 | Valkey index 15 |

`platform_test` is created and migrated by the first database test (or by `make test-db`). The dev worker and API read `.env` and never see these changes. Guards in `tests/testenv.py` stop the run if the database does not end in `_test`, the bucket is `zyrox-local`, or the Valkey index is 0.

Creating the database needs the local `postgres` superuser (the same one `make migrate-roundtrip` uses). This is test tooling only, never app code.

## Reset the test database

If a crashed run left rows behind, drop it. It is recreated and migrated on the next run:

```
docker compose exec postgres psql -U postgres -c "drop database platform_test with (force)"
```

## CI is unchanged

GitHub Actions sets `CI=true`, so nothing is redirected there. CI runs on its own disposable services.

## Still on the dev stack

`make e2e-real`, `scripts/e2e_seed.py`, `scripts.classify_eval` and `seed_synthetic` work on the dev data on purpose.
