# Local development (macOS/Linux). Run `make help` for the list.
SHELL := /bin/bash
APP_PORT ?= 8080

.PHONY: help env install db db-stop db-status db-docker app backend frontend test test-redis docker docker-logs stop clean mobile-sync android apk ios vapid location-key turn-secret

help: ## Show commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

env: ## Create .env files with a random database password (once)
	@if [ ! -f .env ]; then \
	  PW=$$(python3 -c "import secrets;print(secrets.token_urlsafe(24))"); \
	  RPW=$$(python3 -c "import secrets;print(secrets.token_urlsafe(24))"); \
	  LKEY=$$(python3 -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"); \
	  sed -e "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$$PW/" -e "s/^REDIS_PASSWORD=.*/REDIS_PASSWORD=$$RPW/" \
	      -e "s#^LOCATION_ENCRYPTION_KEY=.*#LOCATION_ENCRYPTION_KEY=$$LKEY#" .env.example > .env; \
	  sed -e "s/:change-me-to-a-long-random-string@localhost:5441/:$$PW@localhost:5441/" \
	      -e "s/:change-me-to-a-long-random-string@localhost:6390/:$$RPW@localhost:6390/" backend/.env.example > backend/.env; \
	  echo "Created .env and backend/.env"; \
	else echo ".env already exists"; fi

install: ## Install backend (venv) and frontend dependencies
	cd backend && python3 -m venv .venv && .venv/bin/pip install -q -r requirements-dev.txt
	cd frontend && npm install

db: env ## Start PostgreSQL (localhost:5441) + Redis (localhost:6390) locally, no Docker
	scripts/local-services.sh start

db-stop: ## Stop the local PostgreSQL + Redis (data kept in .local/)
	scripts/local-services.sh stop

db-status: ## Show whether local PostgreSQL + Redis are running
	scripts/local-services.sh status

db-docker: env ## Alternative: run PostgreSQL + Redis in Docker instead (same ports; stop the local ones first)
	docker compose up -d --wait db redis

app: ## Run the whole platform (built web app + API) like production on http://localhost:8010
	cd frontend && npm run build
	cd backend && STATIC_DIR=../frontend/dist .venv/bin/uvicorn app.main:app --port 8010 --workers 2

backend: ## Run FastAPI with auto-reload on http://localhost:8010
	cd backend && .venv/bin/uvicorn app.main:app --reload --port 8010

frontend: ## Run Vite dev server on http://localhost:5173
	cd frontend && npm run dev

test: ## Run backend + frontend tests (needs `make db`; uses a separate messenger_test database)
	scripts/local-services.sh ensure-test-db
	cd backend && set -a && source .env && set +a && \
	  REDIS_URL= DATABASE_URL=$${DATABASE_URL%/messenger}/messenger_test .venv/bin/python -m pytest -q
	cd frontend && npm test

test-redis: ## Backend suite again in scale-out mode (Redis: shared limits, real-time fan-out, cache)
	cd backend && set -a && source .env && set +a && \
	  TEST_REDIS_URL=$${REDIS_URL%/0}/1 DATABASE_URL=$${DATABASE_URL%/messenger}/messenger_test .venv/bin/python -m pytest -q

docker: env ## Build and run the full stack in Docker on http://localhost:8080
	docker compose up -d --build --wait
	@echo "Open http://localhost:$(APP_PORT)"

docker-logs: ## Follow app container logs
	docker compose logs -f app

stop: ## Stop containers (data is kept)
	docker compose down

clean: ## Stop containers AND delete the database volume
	docker compose down -v

# ---------------------------------------------------------------- mobile apps (Capacitor)
# The apps load your hosted site: set CAP_SERVER_URL to its https:// address, e.g.
#   make android CAP_SERVER_URL=https://foryou.onrender.com
CAP_SERVER_URL ?=

mobile-sync: ## Build the web app and copy it + config into the Android/iOS projects
	cd frontend && npm run build && CAP_SERVER_URL=$(CAP_SERVER_URL) npx cap sync

android: mobile-sync ## Open the Android project in Android Studio
	cd frontend && npx cap open android

apk: mobile-sync ## Build a debug APK (needs Android Studio / JDK) -> frontend/android/app/build/outputs/apk/debug/
	cd frontend/android && ./gradlew assembleDebug

ios: mobile-sync ## Open the iOS project in Xcode
	cd frontend && npx cap open ios

turn-secret: ## Print a new TURN_SHARED_SECRET (our own call relay; same value for backend and coturn)
	@python3 -c "import secrets;print('TURN_SHARED_SECRET=' + secrets.token_urlsafe(48))"

location-key: ## Print a new LOCATION_ENCRYPTION_KEY (Find My Device encryption at rest)
	@python3 -c "import base64,os;print('LOCATION_ENCRYPTION_KEY=' + base64.b64encode(os.urandom(32)).decode())"

vapid: ## Print a new Web Push (VAPID) key pair for .env / Render
	cd backend && .venv/bin/python scripts/gen_vapid.py
