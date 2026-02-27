.PHONY: dev test lint format doctor deploy frontend-dev frontend-build bootstrap-backend venv-rebuild deps-install deps-verify release-preflight release-preflight-cloud release-smoke release-rollback-dry-run local-up local-down local-logs local-smoke

PYTHON ?= python3
VENV_PYTHON := $(if $(wildcard ./venv/bin/python),./venv/bin/python,$(wildcard ./venv/bin/python3))
ifneq ($(VENV_PYTHON),)
PYTHON := $(VENV_PYTHON)
endif

dev:
	$(PYTHON) -m uvicorn backend.main:app --reload

test:
	$(PYTHON) -m pytest backend/tests/ -v

lint:
	$(PYTHON) -m ruff check backend/

format:
	$(PYTHON) -m black backend/

doctor:
	$(PYTHON) -c "import backend.main; import backend.core.auth; import backend.core.calm_card; import backend.core.config; print('doctor: ok')"

deploy:
	./infra/deploy.sh

frontend-dev:
	cd frontend && npm run dev

frontend-build:
	cd frontend && npm run build

venv-rebuild:
	./scripts/bootstrap_backend_env.sh rebuild

deps-install:
	./scripts/bootstrap_backend_env.sh install

deps-verify:
	$(PYTHON) -c "import backend.main"
	$(MAKE) doctor

bootstrap-backend: venv-rebuild deps-install deps-verify lint test

release-preflight:
	./scripts/release_preflight.sh

release-preflight-cloud:
	./scripts/release_preflight.sh --check-cloud

release-smoke:
	./scripts/release_smoke.sh

release-rollback-dry-run:
	./scripts/rollback_dry_run.sh

local-up:
	@if [ ! -f backend/.env.local ]; then \
		cp backend/.env.local.example backend/.env.local; \
		echo "Created backend/.env.local from template. Set GEMINI_API_KEY before use."; \
	fi
	docker compose -f docker-compose.local.yml up -d --build

local-down:
	docker compose -f docker-compose.local.yml down

local-logs:
	docker compose -f docker-compose.local.yml logs -f --tail=200

local-smoke:
	./scripts/local_smoke.sh
