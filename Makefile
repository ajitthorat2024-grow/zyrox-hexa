# Short commands. Needs make, uv, Node 22+, pnpm and Docker (WSL2 on Windows).
UV ?= uv
PNPM ?= pnpm
DASH := apps/dashboard
export NEXT_TELEMETRY_DISABLED := 1

.PHONY: install up down migrate migrate-roundtrip seed rest-account api worker dash dashboard lint test-fast test e2e e2e-real openapi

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

# A REST mailbox for trying POST /api/v1/messages. Prints the API key once.
rest-account:
	$(UV) run python -m scripts.create_rest_account

# Every migration must apply, undo and apply again, on an empty database.
migrate-roundtrip:
	$(UV) run alembic upgrade head
	$(UV) run alembic downgrade base
	$(UV) run alembic upgrade head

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
