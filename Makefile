.PHONY: help dev dev-web dev-be dev-worker demo demo-reset doctor \
        build test test-api test-api-serial test-api-cov test-e2e \
        lint typecheck format format-check hooks-install clean setup \
        docker-up docker-down docker-build docker-up-core docker-up-service docker-logs \
        gen-openapi gen-sdk-types check-sdk-types check-docs verify-arch \
        verify-migrations verify-pg

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
	  awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

# Development
dev: dev-web ## Start web dev server (bare `pnpm dev` is disabled)

dev-web: ## Start frontend only (Next.js App Router on :3000)
	cd apps/web && pnpm next dev -p 3000

dev-be: ## Start FastAPI modular monolith only (:8000, --no-server-header)
	cd apps/api && uv run uvicorn api.main:app --reload --port 8000 --no-server-header

dev-worker: ## Start the transactional outbox & durable queue worker
	uv run --project apps/api python -m api.workers.queue_worker

demo: ## Launch zero-config seeded local demo (web :3000 + api :8000)
	pnpm demo

demo-reset: ## Reset local SQLite demo.db and launch seeded demo
	pnpm demo --reset

doctor: ## Verify local Node, pnpm, uv, Python, and Playwright toolchain
	pnpm demo --doctor

install-fast: ## Install deps without frozen lockfile check
	pnpm install --no-frozen-lockfile

build: ## Build all monorepo apps and packages
	pnpm build

test: ## Run monorepo frontend/package Jest suites
	pnpm test

test-api: ## Run FastAPI pytest suite (uv + xdist)
	cd apps/api && uv run python -m pytest -q

test-api-serial: ## Run FastAPI pytest suite serially (debug, no xdist)
	cd apps/api && uv run python -m pytest -q -o addopts=""

test-api-cov: ## Run FastAPI pytest suite with coverage report
	cd apps/api && uv run python -m pytest --cov=api --cov-report=term -q

test-e2e: ## Run Playwright E2E + axe-core accessibility suite
	pnpm test:e2e

lint: ## Lint all JavaScript/TypeScript packages
	pnpm lint

typecheck: ## TypeScript type checking across monorepo
	pnpm typecheck

format: ## Format code and docs with Prettier
	pnpm format

format-check: ## Verify Prettier formatting
	pnpm format:check

hooks-install: ## Install Husky + pre-commit git hooks
	pnpm prepare

# Codegen & Verification
gen-openapi: ## Regenerate OpenAPI schemas (specs/api and docs/backend)
	uv run --project apps/api python scripts/gen_openapi.py

gen-sdk-types: ## Regenerate TypeScript SDK types from OpenAPI schema
	pnpm gen:sdk-types

check-sdk-types: ## Verify generated TypeScript SDK types match OpenAPI
	pnpm check:sdk-types

check-docs: ## Verify relative Markdown links cleanly
	uv run --project apps/api python scripts/check_doc_links.py

verify-arch: ## Verify architectural tier boundaries and agent isolation
	uv run --project apps/api python scripts/verify_architecture.py

verify-migrations: ## Run Alembic upgrade/downgrade chain on PostgreSQL
	pnpm verify:migrations

verify-pg: ## Verify PostgreSQL 16 + pgvector migrations & FORCE RLS (0077/0078)
	pnpm verify:pg

# Setup & Cleanup
setup: ## Initial local setup (install deps, build packages, copy .env)
	pnpm install
	pnpm build
	cp -n .env.example .env || true

clean: ## Remove build artifacts and caches
	pnpm clean
	find . -name "node_modules" -type d -prune -exec rm -rf {} + 2>/dev/null || true
	find . -name "dist" -type d -prune -exec rm -rf {} + 2>/dev/null || true
	find . -name ".next" -type d -prune -exec rm -rf {} + 2>/dev/null || true
	find . -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true

# Docker
docker-up: ## Start all services with Docker Compose
	docker compose up -d

docker-down: ## Stop all Docker Compose services
	docker compose down

docker-build: ## Build all Docker images
	docker compose build

docker-up-core: ## Start core infrastructure (postgres + redis)
	docker compose up -d postgres redis

docker-up-service: ## Start a single service: make docker-up-service S=<service>
	docker compose up -d $(S)

docker-logs: ## Tail logs for a service: make docker-logs S=<service>
	docker compose logs -f $(S)
