.DEFAULT_GOAL := help
API := cd services/api &&
WEB := cd apps/web &&

.PHONY: help setup database dev api web check test e2e live docker docker-down

help: ## Show these commands
	@awk -F ':.*## ' '/^[a-z0-9-]+:.*## /{printf "  make %-12s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

setup: .env ## Install everything, create .env and prepare the local database
	$(API) uv sync
	$(WEB) npm ci
	$(MAKE) database

.env:
	@umask 077 && awk -v secret="$$(openssl rand -hex 32)" -v password="$$(openssl rand -hex 16)" \
		'/^SECRET_KEY=/{$$0="SECRET_KEY=" secret} /^POSTGRES_PASSWORD=/{$$0="POSTGRES_PASSWORD=" password} {print}' \
		.env.example > .env
	@echo "Created .env. Add GROQ_API_KEY and DEEPGRAM_API_KEY to it."

database: ## Create and migrate the local databases
	@createdb samvadah 2>/dev/null || true
	@createdb samvadah_test 2>/dev/null || true
	$(API) uv run alembic upgrade head

dev: ## Run the API on :8000 and the site on :3000
	$(MAKE) -j2 api web

api: ## Run only the API
	$(API) uv run uvicorn app.main:create_app --factory --port 8000 --reload --reload-dir app

web: ## Run only the site
	$(WEB) npm run dev

check: ## Lint and type-check everything
	$(API) uv run ruff check . && uv run ruff format --check . && uv run mypy app
	$(WEB) npm run lint && npm run typecheck

test: ## Run API and site tests, without keys or quota
	$(API) uv run pytest -q
	$(WEB) npm test

e2e: ## Run browser tests against the API in mock mode
	$(WEB) npm run e2e

live: ## Check the real services. Uses Groq quota and Deepgram credit
	$(API) uv run pytest -m live -s

docker: .env ## Build and start everything in Docker on http://localhost:8080
	docker compose up --build --detach --wait

docker-down: ## Stop the Docker version. Data is kept
	docker compose down
