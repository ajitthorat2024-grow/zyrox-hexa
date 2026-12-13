# Short commands. Needs make, uv, Node 22+, pnpm and Docker (WSL2 on Windows).
UV ?= uv
PNPM ?= pnpm
DASH := apps/dashboard
export NEXT_TELEMETRY_DISABLED := 1

.PHONY: install up down migrate migrate-roundtrip test-db seed seed-demo-customers api worker dash dashboard lint test-fast test e2e e2e-real openapi

install:
	$(UV) sync
	$(PNPM) --dir $(DASH) install --frozen-lockfile

up:
	docker compose up -d --wait

down:
	docker compose down

migrate:
	$(UV) run alembic upgrade head

# The first admin for local development. Prints the password once.
seed:
	$(UV) run python -m scripts.seed_admin

# The invented demo customer database (read-only reader, local only; ADR-0019).
seed-demo-customers:
	$(UV) run python -m scripts.seed_synthetic customers

# Every migration must apply, undo and apply again. Runs on a throwaway database that is dropped
# afterwards: undoing migrations deletes data, so it never touches your real local database.
migrate-roundtrip:
	$(UV) run python -m scripts.migrate_roundtrip

api:
	$(UV) run uvicorn apps.api.main:app --reload --port 8000

worker:
	$(UV) run python -m apps.worker

dash dashboard:
	$(PNPM) --dir $(DASH) dev

lint:
	$(UV) run ruff format --check .
	$(UV) run ruff check .
	$(UV) run mypy
	$(PNPM) --dir $(DASH) lint
	$(PNPM) --dir $(DASH) typecheck
	$(PNPM) --dir $(DASH) format:check

# Create and migrate the test database (platform_test) that local test runs use. Optional: the
# tests do it themselves on first run. Your dev database is never touched.
test-db:
	$(UV) run python -m scripts.test_db

test-fast:
	$(UV) run pytest tests/unit

test:
	$(UV) run pytest

# Needs the browser once: pnpm --dir apps/dashboard exec playwright install chromium
e2e:
	$(PNPM) --dir $(DASH) e2e

# Real sign in against the API and database. Needs `make up migrate` first.
e2e-real:
	$(PNPM) --dir $(DASH) e2e:real

openapi:
	$(UV) run python -m scripts.export_openapi
	$(PNPM) --dir $(DASH) openapi
