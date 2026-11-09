.PHONY: run down logs db env help dev prod local-prod cloud client-dev electron-dev create-migration migrate init reset run-parser stop-parser test test-unit test-db test-mirror test-client test-all tenant user promote demote encryption rotate backfill-author-chunks backfill-trajectory-alignment migrate-v2 audit-analysis refresh-analysis render-arch

# Default target
help:
	@echo "Environment commands:"
	@echo "  env <type>           - Generate .env file (dev|dev-cloud|prod|local-prod|cloud|client-dev)"
	@echo ""
	@echo "Deployment commands:"
	@echo "  run <env>            - Start environment (dev|dev-cloud|prod|local-prod|cloud|client-dev)"
	@echo "  down [env]           - Stop environment (or all if no env specified)"
	@echo "  logs <env>           - View logs for environment"
	@echo ""
	@echo "Development modes:"
	@echo "  make run dev         - Development with local PostgreSQL + object store (Docker)"
	@echo "  make run dev-cloud   - Development with cloud PostgreSQL + GCP Storage (Docker)"
	@echo "  make run electron-dev - Electron development (native, no Docker)"
	@echo ""
	@echo "OCR Parser (native macOS with MPS/MLX):"
	@echo "  make run-parser      - Start OCR parser natively (MPS acceleration)"
	@echo "  make stop-parser     - Stop native OCR parser"
	@echo ""
	@echo "Examples:"
	@echo "  make env dev         - Generate .env for local development"
	@echo "  make env dev-cloud   - Generate .env for development with cloud storage"
	@echo "  make run dev         - Start development environment (local storage)"
	@echo "  make run dev-cloud   - Start development environment (cloud storage)"
	@echo "  make env client-dev  - Generate client .env"
	@echo "  make run client-dev  - Start client development server"
	@echo "  make down dev        - Stop development environment"
	@echo "  make down            - Stop all environments"
	@echo ""
	@echo "Database commands:"
	@echo "  db create-migration name=<name> - Create migration"
	@echo "  db migrate                      - Apply migrations"
	@echo "  db init                         - Initialize database"
	@echo "  db reset                        - Reset database and run migrations"
	@echo ""
	@echo "Testing commands:"
	@echo "  test                 - pytest -m 'not live' (no database needed)"
	@echo "  test database        - TEST_DATABASE_URL-gated suites, one process per file (needs pgvector Postgres)"
	@echo "  test mirror          - Algorithmic Mirror door suites (missing deps fail, not skip)"
	@echo "  test client          - client type-check, ESLint and vitest"
	@echo "  test all             - all of the above"
	@echo "  test-unit / test-db / test-mirror / test-client / test-all  - Direct targets"
	@echo ""
	@echo "More examples:"
	@echo "  make env cloud                   - Generate cloud .env"
	@echo "  make env client-dev              - Generate client .env"
	@echo "  make run cloud                   - Start cloud environment"
	@echo "  make logs local-prod             - View local-prod logs"
	@echo "  make db create-migration name=users - Create users migration"

# Re-queue existing git-sourced datasets under ADR-058 author chunking.
# Mutates dataset.settings to set code_chunking_method="author", drops
# the dataset's objects/topics/reduced_* rows, and flips status=pending
# so the processing server picks it up. Working tree is preserved; the
# adapter unshallows it on the next sync if needed.
#
#   make backfill-author-chunks id=629
#   make backfill-author-chunks id="629 731"
#   make backfill-author-chunks id=629 min_lines=10 cloud=1
backfill-author-chunks:
	@if [ -z "$(id)" ]; then \
		echo "Usage: make backfill-author-chunks id=<dataset_id> [id=\"<id1> <id2>\"] [min_lines=N] [ignore_ws=true|false] [cloud=1]"; \
		exit 1; \
	fi; \
	COMPOSE="docker compose"; \
	if [ "$(cloud)" = "1" ] || [ "$(cloud)" = "true" ]; then \
		COMPOSE="docker compose -f docker-compose.cloud.yaml"; \
	fi; \
	EXTRA=""; \
	if [ -n "$(min_lines)" ]; then EXTRA="$$EXTRA --min-region-lines $(min_lines)"; fi; \
	if [ -n "$(ignore_ws)" ]; then EXTRA="$$EXTRA --ignore-whitespace $(ignore_ws)"; fi; \
	$$COMPOSE exec processing-server python backfill_git_chunks.py $(id) $$EXTRA

# Migrate a legacy dataset to the v2 engine (Phase 4, spec §9). Embeddings
# migrate verbatim (no provider calls); analysis is regenerated; the cutover
# (settings.engine="v2") is atomic at the end. Rollback = unset the flag.
#
#   make migrate-v2 id=629
#   make migrate-v2 id="629 731" cloud=1
#   make migrate-v2 id=629 inline=1     # run in-process, no workers needed
migrate-v2:
	@if [ -z "$(id)" ]; then \
		echo "Usage: make migrate-v2 id=<dataset_id> [id=\"<id1> <id2>\"] [inline=1] [cloud=1]"; \
		exit 1; \
	fi; \
	COMPOSE="docker compose"; \
	if [ "$(cloud)" = "1" ] || [ "$(cloud)" = "true" ]; then \
		COMPOSE="docker compose -f docker-compose.cloud.yaml"; \
	fi; \
	EXTRA=""; \
	if [ "$(inline)" = "1" ] || [ "$(inline)" = "true" ]; then EXTRA="--inline"; fi; \
	$$COMPOSE exec processing-server python migrate_v2.py $$EXTRA $(id)

# Audit the v2 analysis plane (ADR-072 follow-up): what each v2 dataset's
# layout and topic sets were built with, and why they are stale. Read-only.
# Runs in the processing-server container — where the job workers live, so
# "is umap-learn installed" is the worker's answer.
#
#   make audit-analysis                      # every dataset
#   make audit-analysis ids="455 456 461"
#   make audit-analysis public=1 json=1
#   make audit-analysis producers=top_down,bottom_up   # judge against these producers
audit-analysis:
	@COMPOSE="docker compose"; \
	if [ "$(cloud)" = "1" ] || [ "$(cloud)" = "true" ]; then \
		COMPOSE="docker compose -f docker-compose.cloud.yaml"; \
	fi; \
	EXTRA=""; \
	if [ "$(public)" = "1" ] || [ "$(public)" = "true" ]; then EXTRA="$$EXTRA --public"; fi; \
	if [ "$(json)" = "1" ] || [ "$(json)" = "true" ]; then EXTRA="$$EXTRA --json"; fi; \
	if [ -n "$(producers)" ]; then EXTRA="$$EXTRA --producers $(producers)"; fi; \
	$$COMPOSE exec processing-server python -m shared.analysis.audit $$EXTRA $(ids)

# Rebuild stale v2 layouts and topic sets from the STORED embeddings (no
# re-embedding), one dataset at a time, through the same path as the owner's
# /reprocess. Dry run by default: pass dry_run=0 (or apply=1) to enqueue.
#
#   make refresh-analysis ids="455 456 461" producers=top_down,bottom_up   # dry run
#   make refresh-analysis ids="455 456 461" producers=top_down,bottom_up dry_run=0
#   make refresh-analysis public=1 dry_run=0
#   make refresh-analysis all=1 include_live=1 force=1 dry_run=0
#   make refresh-analysis ids=455 inline=1 dry_run=0   # run the queue in-process (no workers needed)
refresh-analysis:
	@if [ -z "$(ids)" ] && [ "$(public)" != "1" ] && [ "$(all)" != "1" ]; then \
		echo "Usage: make refresh-analysis ids=<id> | ids=\"<id1> <id2>\" | public=1 | all=1 [producers=top_down,bottom_up] [dry_run=0] [include_live=1] [force=1] [inline=1] [timeout=SECONDS] [cloud=1]"; \
		exit 1; \
	fi; \
	COMPOSE="docker compose"; \
	if [ "$(cloud)" = "1" ] || [ "$(cloud)" = "true" ]; then \
		COMPOSE="docker compose -f docker-compose.cloud.yaml"; \
	fi; \
	EXTRA=""; \
	if [ "$(public)" = "1" ] || [ "$(public)" = "true" ]; then EXTRA="$$EXTRA --public"; fi; \
	if [ "$(all)" = "1" ] || [ "$(all)" = "true" ]; then EXTRA="$$EXTRA --all"; fi; \
	if [ -n "$(producers)" ]; then EXTRA="$$EXTRA --producers $(producers)"; fi; \
	if [ "$(dry_run)" = "0" ] || [ "$(dry_run)" = "false" ] || [ "$(apply)" = "1" ] || [ "$(apply)" = "true" ]; then EXTRA="$$EXTRA --apply"; fi; \
	if [ "$(include_live)" = "1" ] || [ "$(include_live)" = "true" ]; then EXTRA="$$EXTRA --include-live"; fi; \
	if [ "$(force)" = "1" ] || [ "$(force)" = "true" ]; then EXTRA="$$EXTRA --force"; fi; \
	if [ "$(inline)" = "1" ] || [ "$(inline)" = "true" ]; then EXTRA="$$EXTRA --inline"; fi; \
	if [ -n "$(timeout)" ]; then EXTRA="$$EXTRA --timeout $(timeout)"; fi; \
	$$COMPOSE exec processing-server python -m shared.analysis.refresh $$EXTRA $(ids)

# Re-render the architecture figures (docs/img/architecture-{light,dark}.png,
# docs/architecture-figure.pdf) from docs/architecture-diagram.html.
# Needs Playwright + Chromium:
#   npm i -g playwright && npx playwright install chromium
render-arch:
	NODE_PATH="$$(npm root -g)" node scripts/render-architecture.cjs

# Compute DTW success-spine alignment scores for a chunked dataset and
# write them into its metadata-table as traj_step / traj_deviation /
# traj_spine_pos / traj_outcome columns. Powers the sisters view's
# "Aligned" geometry; the columns also appear in Color By / Size By /
# Metadata Filters automatically.
#
#   make backfill-trajectory-alignment id=629
#   make backfill-trajectory-alignment id="629 731" success=success
#   make backfill-trajectory-alignment id=629 success=all         # unsupervised: spine over ALL trajectories (anomaly lens); no labels needed
#   make backfill-trajectory-alignment id=629 label_column=metadata:success success=true   # outcome from a metadata/CSV column
#   make backfill-trajectory-alignment id=629 label_column=hdbscan_cluster_topic bins=32 cloud=1
backfill-trajectory-alignment:
	@if [ -z "$(id)" ]; then \
		echo "Usage: make backfill-trajectory-alignment id=<dataset_id> [id=\"<id1> <id2>\"] [success=<label>] [label_column=<col>] [bins=N] [cloud=1]"; \
		exit 1; \
	fi; \
	COMPOSE="docker compose"; \
	if [ "$(cloud)" = "1" ] || [ "$(cloud)" = "true" ]; then \
		COMPOSE="docker compose -f docker-compose.cloud.yaml"; \
	fi; \
	EXTRA=""; \
	if [ -n "$(success)" ]; then EXTRA="$$EXTRA --success-value $(success)"; fi; \
	if [ -n "$(label_column)" ]; then EXTRA="$$EXTRA --label-column $(label_column)"; fi; \
	if [ -n "$(bins)" ]; then EXTRA="$$EXTRA --spine-bins $(bins)"; fi; \
	$$COMPOSE exec processing-server python backfill_trajectory_alignment.py $(id) $$EXTRA

# Universal database command
db:
	@if [ "$(cloud)" = "1" ] || [ "$(cloud)" = "true" ]; then \
		COMPOSE="docker compose -f docker-compose.cloud.yaml"; \
	else \
		COMPOSE="docker compose"; \
	fi; \
	if [ "$(filter-out $@,$(MAKECMDGOALS))" = "create-migration" ]; then \
		if [ -z "$(name)" ]; then \
			echo "Error: Migration name required. Usage: make db create-migration name=your_migration_name"; \
			exit 1; \
		fi; \
		$$COMPOSE run --rm db-init alembic revision -m "$(name)" --autogenerate; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "migrate" ]; then \
		$$COMPOSE run --rm db-init python scripts/manage_db.py migrate; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "init" ]; then \
		$$COMPOSE run --rm db-init python scripts/manage_db.py init; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "reset" ]; then \
		$$COMPOSE run --rm db-init python scripts/manage_db.py reset-migrate; \
	else \
		echo "Usage: make db <command> [cloud=1]"; \
		echo "  make db create-migration name=<name>  # Create migration"; \
		echo "  make db migrate                       # Apply migrations"; \
		echo "  make db init                          # Initialize database"; \
		echo "  make db reset                         # Reset database and run migrations"; \
		echo ""; \
		echo "Add cloud=1 to target the Cloud SQL instance defined in docker-compose.cloud.yaml"; \
		echo "  make db migrate cloud=1               # Apply migrations against Cloud SQL"; \
	fi

# Catch-all rule for db subcommands
create-migration migrate init reset:
	@:

# Tenant CRUD (ADR-053) — runs in the db-init container so the
# DB_HOST/DB_PORT env vars resolve to the running PostgreSQL service.
# Pass `cloud=1` to operate against the Cloud SQL instance defined in
# docker-compose.cloud.yaml instead of the local-storage Postgres.
# Examples:
#   make tenant create name="Acme"               # local dev DB
#   make tenant create name="Acme" cloud=1       # cloud (Cloud SQL)
#   make tenant create name="Acme" slug=acme cloud=1
#   make tenant rotate-keys slug=acme cloud=1
#   make tenant list cloud=1
tenant:
	@COMPOSE="docker compose"; \
	if [ "$(cloud)" = "1" ] || [ "$(cloud)" = "true" ]; then \
		COMPOSE="docker compose -f docker-compose.cloud.yaml"; \
	fi; \
	if [ "$(filter-out $@,$(MAKECMDGOALS))" = "create" ]; then \
		if [ -z "$(name)" ]; then \
			echo "Error: tenant name required. Usage: make tenant create name=\"Acme\" [slug=acme] [cloud=1]"; \
			exit 1; \
		fi; \
		EXTRA=""; \
		if [ -n "$(slug)" ]; then EXTRA="$$EXTRA --slug $(slug)"; fi; \
		if [ -n "$(allowed_frame_origins)" ]; then EXTRA="$$EXTRA --allowed-frame-origins $(allowed_frame_origins)"; fi; \
		$$COMPOSE run --rm db-init python scripts/manage_tenants.py create --name "$(name)" $$EXTRA; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "rotate-keys" ]; then \
		if [ -z "$(slug)" ]; then \
			echo "Error: tenant slug required. Usage: make tenant rotate-keys slug=acme [cloud=1]"; \
			exit 1; \
		fi; \
		$$COMPOSE run --rm db-init python scripts/manage_tenants.py rotate-keys --slug $(slug); \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "list" ]; then \
		$$COMPOSE run --rm db-init python scripts/manage_tenants.py list; \
	else \
		echo "Usage:"; \
		echo "  make tenant create name=\"<Name>\" [slug=<slug>] [cloud=1]"; \
		echo "  make tenant rotate-keys slug=<slug> [cloud=1]"; \
		echo "  make tenant list [cloud=1]"; \
	fi

# User-role management (ADR-056 Phase B). Mirrors the `tenant` target.
#
# Examples:
#   make user list                              # local Postgres
#   make user list cloud=1                      # Cloud SQL
#   make user promote email="admin@example.com" cloud=1
#   make user demote email="admin@example.com" cloud=1
user:
	@COMPOSE="docker compose"; \
	if [ "$(cloud)" = "1" ] || [ "$(cloud)" = "true" ]; then \
		COMPOSE="docker compose -f docker-compose.cloud.yaml"; \
	fi; \
	if [ "$(filter-out $@,$(MAKECMDGOALS))" = "promote" ]; then \
		if [ -z "$(email)" ]; then \
			echo "Error: email required. Usage: make user promote email=\"a@b.com\" [cloud=1]"; \
			exit 1; \
		fi; \
		$$COMPOSE run --rm db-init python scripts/manage_users.py promote --email "$(email)"; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "demote" ]; then \
		if [ -z "$(email)" ]; then \
			echo "Error: email required. Usage: make user demote email=\"a@b.com\" [cloud=1]"; \
			exit 1; \
		fi; \
		$$COMPOSE run --rm db-init python scripts/manage_users.py demote --email "$(email)"; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "list" ]; then \
		$$COMPOSE run --rm db-init python scripts/manage_users.py list; \
	else \
		echo "Usage:"; \
		echo "  make user promote email=\"<email>\" [cloud=1]"; \
		echo "  make user demote  email=\"<email>\" [cloud=1]"; \
		echo "  make user list [cloud=1]"; \
	fi

# Catch-all sub-targets for `make user <cmd>` so make doesn't error
# on unknown targets like `promote` / `demote`.
promote demote:
	@:

# Encryption-at-rest key rotation (ADR-057 D.5). Mirrors `make user`.
#
# Pre-flight: set LATENTLAB_ENCRYPTION_KEYS="new,old" in the env so
# the running services can decrypt with EITHER key during the
# rotation window. After this command succeeds, drop the old key.
#
# Examples:
#   make encryption rotate                  # local Postgres
#   make encryption rotate cloud=1          # Cloud SQL
#   make encryption rotate cloud=1 dry=1    # report what would change
encryption:
	@COMPOSE="docker compose"; \
	if [ "$(cloud)" = "1" ] || [ "$(cloud)" = "true" ]; then \
		COMPOSE="docker compose -f docker-compose.cloud.yaml"; \
	fi; \
	if [ "$(filter-out $@,$(MAKECMDGOALS))" = "rotate" ]; then \
		EXTRA=""; \
		if [ "$(dry)" = "1" ] || [ "$(dry)" = "true" ]; then EXTRA="--dry-run"; fi; \
		$$COMPOSE run --rm db-init python scripts/rotate_encryption.py $$EXTRA; \
	else \
		echo "Usage:"; \
		echo "  make encryption rotate [cloud=1] [dry=1]"; \
		echo ""; \
		echo "Set LATENTLAB_ENCRYPTION_KEYS='new,old' before running."; \
		echo "Re-encrypts every value with the primary (first) key."; \
	fi

# Catch-all sub-target for `make encryption <cmd>`.
rotate:
	@:

# Catch-all for tenant subcommands so make doesn't complain about
# 'create', 'rotate-keys', 'list' being unknown targets.
rotate-keys list:
	@:

# Universal run command
run:
	@if [ "$(filter-out $@,$(MAKECMDGOALS))" = "dev" ]; then \
		echo "Starting development environment with local storage..."; \
		docker compose --profile local-storage -f docker-compose.yaml up --build -d; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "dev-cloud" ]; then \
		echo "Starting development environment with cloud storage..."; \
		docker compose --profile cloud-storage -f docker-compose.yaml up --build -d; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "prod" ]; then \
		docker compose -f docker-compose.base.yaml -f docker-compose.prod-proxy.yaml build --no-cache; \
		docker compose -f docker-compose.base.yaml -f docker-compose.prod-proxy.yaml up -d; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "local-prod" ]; then \
		docker compose -f docker-compose.base.yaml -f docker-compose.prod-local.yaml build --no-cache; \
		docker compose -f docker-compose.base.yaml -f docker-compose.prod-local.yaml up -d; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "slim" ]; then \
		echo "Starting slim deployment (no Ollama, API-based chat/embeddings, CPU-only torch)..."; \
		docker compose -f docker-compose.base.yaml -f docker-compose.slim.yaml build; \
		docker compose -f docker-compose.base.yaml -f docker-compose.slim.yaml up -d; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "cloud" ]; then \
		PARSER_URL="$${OCR_PARSER_URL:-$$(grep -E '^[[:space:]]*OCR_PARSER_URL=' .env 2>/dev/null | tail -n1 | cut -d= -f2-)}"; \
		PARSER_URL="$$(printf '%s' "$$PARSER_URL" | tr -d '[:space:]')"; \
		PARSER_HOST="$$(printf '%s' "$$PARSER_URL" | sed -E 's,^[a-zA-Z]+://,,; s,[:/].*$$,,')"; \
		OCR_ON="$${OCR_PARSING:-$$(grep -E '^[[:space:]]*OCR_PARSING=' .env 2>/dev/null | tail -n1 | cut -d= -f2-)}"; \
		OCR_ON="$$(printf '%s' "$$OCR_ON" | tr -d '[:space:]')"; \
		if [ "$$OCR_ON" = "false" ]; then \
			PROFILE=""; \
			echo "OCR_PARSING=false — skipping local ocr-parser build/run"; \
		elif [ -z "$$PARSER_URL" ] || [ "$$PARSER_HOST" = "ocr-parser" ]; then \
			PROFILE="--profile local-parser"; \
			echo "Local ocr-parser (OCR_PARSER_URL is in-cluster) — building & starting it"; \
		else \
			PROFILE=""; \
			echo "External OCR_PARSER_URL=$$PARSER_URL — skipping local ocr-parser build/run"; \
		fi; \
		docker compose -f docker-compose.cloud.yaml $$PROFILE build --no-cache; \
		docker compose -f docker-compose.cloud.yaml $$PROFILE up -d; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "filescape" ]; then \
		echo "Starting filescape landing (client only — no app server, no database)..."; \
		docker compose -f docker-compose.filescape.yaml up --build -d; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "client-dev" ]; then \
		echo "Starting client development server..."; \
		cd client && pnpm dev; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "electron-dev" ]; then \
		echo "Starting Electron development (native, no Docker)..."; \
		cd electron-app && npm start; \
	else \
		echo "Usage: make run <environment>"; \
		echo "  make run dev         # Development with local storage"; \
		echo "  make run dev-cloud   # Development with cloud storage"; \
		echo "  make run prod        # Proxy production"; \
		echo "  make run local-prod  # Local production"; \
		echo "  make run slim        # Slim images, no Ollama (API chat/embeddings)"; \
		echo "  make run cloud       # Cloud deployment"; \
		echo "  make run filescape   # filescape landing page (client only)"; \
		echo "  make run client-dev    # Client development"; \
		echo "  make run electron-dev  # Electron dev (native, no Docker)"; \
	fi

# Catch-all rule to prevent "No rule to make target" errors
dev dev-cloud prod local-prod slim cloud filescape client-dev electron-dev:
	@:

# Universal down command
down:
	@if [ "$(filter-out $@,$(MAKECMDGOALS))" = "dev" ]; then \
		echo "Stopping development environment (local storage)..."; \
		docker compose --profile local-storage -f docker-compose.yaml down; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "dev-cloud" ]; then \
		echo "Stopping development environment (cloud storage)..."; \
		docker compose --profile cloud-storage -f docker-compose.yaml down; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "prod" ]; then \
		docker compose -f docker-compose.base.yaml -f docker-compose.prod-proxy.yaml down; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "local-prod" ]; then \
		docker compose -f docker-compose.base.yaml -f docker-compose.prod-local.yaml down; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "slim" ]; then \
		docker compose -f docker-compose.base.yaml -f docker-compose.slim.yaml down; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "cloud" ]; then \
		docker compose --profile local-parser -f docker-compose.cloud.yaml down; \
	elif [ -z "$(filter-out $@,$(MAKECMDGOALS))" ]; then \
		echo "Stopping all environments..."; \
		-docker compose --profile local-storage -f docker-compose.yaml down 2>/dev/null || true; \
		-docker compose --profile cloud-storage -f docker-compose.yaml down 2>/dev/null || true; \
		-docker compose -f docker-compose.base.yaml -f docker-compose.prod-proxy.yaml down 2>/dev/null || true; \
		-docker compose -f docker-compose.base.yaml -f docker-compose.prod-local.yaml down 2>/dev/null || true; \
		-docker compose -f docker-compose.base.yaml -f docker-compose.slim.yaml down 2>/dev/null || true; \
		-docker compose --profile local-parser -f docker-compose.cloud.yaml down 2>/dev/null || true; \
		-docker compose -f docker-compose.filescape.yaml down 2>/dev/null || true; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "filescape" ]; then \
		docker compose -f docker-compose.filescape.yaml down; \
	else \
		echo "Usage: make down [environment]"; \
		echo "  make down            # Stop all environments"; \
		echo "  make down dev        # Stop development (local storage)"; \
		echo "  make down dev-cloud  # Stop development (cloud storage)"; \
		echo "  make down prod       # Stop proxy production"; \
		echo "  make down local-prod # Stop local production"; \
		echo "  make down slim       # Stop slim deployment"; \
		echo "  make down cloud      # Stop cloud deployment"; \
		echo "  make down filescape  # Stop the filescape landing"; \
	fi

# Universal logs command
logs:
	@if [ "$(filter-out $@,$(MAKECMDGOALS))" = "dev" ]; then \
		docker compose --profile local-storage -f docker-compose.yaml logs -f; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "dev-cloud" ]; then \
		docker compose --profile cloud-storage -f docker-compose.yaml logs -f; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "prod" ]; then \
		docker compose -f docker-compose.base.yaml -f docker-compose.prod-proxy.yaml logs -f; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "local-prod" ]; then \
		docker compose -f docker-compose.base.yaml -f docker-compose.prod-local.yaml logs -f; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "slim" ]; then \
		docker compose -f docker-compose.base.yaml -f docker-compose.slim.yaml logs -f; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "cloud" ]; then \
		docker compose -f docker-compose.cloud.yaml logs -f; \
	else \
		echo "Usage: make logs <environment>"; \
		echo "  make logs dev        # Development logs (local storage)"; \
		echo "  make logs dev-cloud  # Development logs (cloud storage)"; \
		echo "  make logs prod       # Proxy production logs"; \
		echo "  make logs local-prod # Local production logs"; \
		echo "  make logs slim       # Slim deployment logs"; \
		echo "  make logs cloud      # Cloud deployment logs"; \
	fi





# Universal env command
env:
	@if [ "$(filter-out $@,$(MAKECMDGOALS))" = "dev" ]; then \
		if [ -f .env ]; then cp .env .env.backup; fi; \
		cp env.dev.template .env; \
		echo "✅ Created .env from env.dev.template"; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "dev-cloud" ]; then \
		if [ -f .env ]; then cp .env .env.backup; fi; \
		cp env.dev-cloud.template .env; \
		echo "✅ Created .env from env.dev-cloud.template"; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "prod" ]; then \
		if [ -f .env ]; then cp .env .env.backup; fi; \
		cp env.proxy.template .env; \
		echo "✅ Created .env from env.proxy.template"; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "local-prod" ]; then \
		if [ -f .env ]; then cp .env .env.backup; fi; \
		cp env.local.template .env; \
		echo "✅ Created .env from env.local.template"; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "cloud" ]; then \
		if [ -f .env ]; then cp .env .env.backup; fi; \
		cp env.gcp.template .env; \
		echo "✅ Created .env from env.gcp.template"; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "client-dev" ]; then \
		if [ -f client/.env ]; then cp client/.env client/.env.backup; fi; \
		cp env.client-dev.template client/.env; \
		echo "✅ Created client/.env from env.client-dev.template"; \
	elif [ "$(filter-out $@,$(MAKECMDGOALS))" = "filescape" ]; then \
		if [ -f .env ]; then cp .env .env.backup; fi; \
		cp env.filescape.template .env; \
		echo "✅ Created .env from env.filescape.template"; \
	else \
		echo "Usage: make env <environment>"; \
		echo "  make env dev         # Development with local storage"; \
		echo "  make env dev-cloud   # Development with cloud storage"; \
		echo "  make env prod        # Proxy production"; \
		echo "  make env local-prod  # Local production"; \
		echo "  make env cloud       # Cloud deployment"; \
		echo "  make env client-dev  # Client development"; \
		echo "  make env filescape   # filescape landing page (client only)"; \
	fi

# ============================================
# OCR Parser - Native macOS with MPS/MLX
# ============================================
# Run the parser natively on macOS for MPS acceleration.
# This provides significantly faster processing than Docker.
#
# On first run, the script will automatically:
#   - Create a virtual environment (.venv)
#   - Install all dependencies
#   - Install custom_docling

run-parser:
	@cd ocr_parser_service && ./run_native.sh

stop-parser:
	@echo "Stopping OCR Parser..."
	@pkill -f "uvicorn main:app.*8085" 2>/dev/null || echo "No parser process found"
	@echo "OCR Parser stopped"

# ============================================
# Testing
# ============================================
# The Python suites are plain pytest (tests/README.md lists what to pip
# install). CI runs them as .github/workflows/tests.yml and
# mirror-upload.yml; these targets run the same commands locally.
#
#   make test            # pytest -m "not live": everything that needs no database
#   make test database   # the TEST_DATABASE_URL-gated suites. They SKIP silently
#                        # without a database, and each module drops/creates a
#                        # shared schema, so this runs ONE pytest process per file.
#   make test mirror     # the Algorithmic Mirror door suites; a missing
#                        # dependency fails the run instead of skipping it
#   make test client     # client type-check, ESLint and vitest
#   make test all        # all of the above
#
# The database suites need a pgvector Postgres. The default URL matches:
#   docker run -d --name latentlab-test-pg -e POSTGRES_PASSWORD=postgres \
#     -p 55432:5432 pgvector/pgvector:pg15
TEST_DATABASE_URL ?= postgresql+pg8000://postgres:postgres@localhost:55432/postgres
PYTEST ?= pytest

test-unit:
	@$(PYTEST) -m "not live" --tb=short -ra

test-db:
	@status=0; \
	for f in $$(grep -l TEST_DATABASE_URL tests/*.py | grep -v conftest.py | sort); do \
		echo "=== $$f"; \
		DB_LOCAL=true AUTH_SECRET=$${AUTH_SECRET:-local-test-secret} \
			TEST_DATABASE_URL="$(TEST_DATABASE_URL)" \
			$(PYTEST) "$$f" -m "not live" --tb=short -ra || status=1; \
	done; \
	exit $$status

test-mirror:
	@LATENTLAB_REQUIRE_MIRROR_TESTS=1 DB_LOCAL=true AUTH_SECRET=$${AUTH_SECRET:-local-test-secret} \
		$(PYTEST) tests/test_mirror_upload.py tests/test_mirror_preprocessing_progress.py -m "not live" --tb=short -ra

test-client:
	@cd client && pnpm type-check && pnpm exec eslint 'src/**/*.{js,jsx,ts,tsx}' && pnpm test

test-all: test-unit test-db test-mirror test-client

test:
	@case "$(filter-out $@,$(MAKECMDGOALS))" in \
		""|unit) $(MAKE) --no-print-directory test-unit ;; \
		database) $(MAKE) --no-print-directory test-db ;; \
		mirror) $(MAKE) --no-print-directory test-mirror ;; \
		client) $(MAKE) --no-print-directory test-client ;; \
		all) $(MAKE) --no-print-directory test-all ;; \
		*) echo "Usage: make test [unit|database|mirror|client|all]"; exit 2 ;; \
	esac

# Catch-all for test subcommands
unit database mirror client all:
	@:
