#!/bin/bash

# Exit immediately if a command exits with a non-zero status.
set -e

# --- Configuration ---
COMPOSE_FILES="-f docker-compose.base.yaml -f docker-compose.prod-local.yaml"
DB_INIT_SERVICE="db-init"
OBJECT_STORE_SERVICE="object-store"
APP_SERVER_SERVICE="app-server"
POSTGRES_SERVICE="postgres"
WAIT_TIME=90 # seconds to wait for services to initialize

# --- Helper Functions ---
info() {
    echo "INFO: $1"
}

success() {
    echo "✅ SUCCESS: $1"
}

fail() {
    echo "❌ ERROR: $1" >&2
    exit 1
}

# --- Main Script ---

# 1. Clean up previous environment
info "Stopping and removing existing containers, volumes, and networks..."
# The @ suppresses "no such file" errors if .env doesn't exist
docker compose $COMPOSE_FILES down -v --remove-orphans
info "Removing old .env file..."
rm -f .env .env.backup
success "Cleanup complete."

# 2. Set up environment
info "Generating new .env file from template..."
make env local-prod
if [ ! -f .env ]; then
    fail ".env file was not created. Check 'make env local-prod' command."
fi
success ".env file created."

# 3. Start application
info "Starting the application stack with 'make run local-prod'..."
make run local-prod
info "Waiting ${WAIT_TIME} seconds for services to initialize..."
sleep $WAIT_TIME

# 4. Verification
info "--- Starting Verification ---"

# Check 1: Verify `db-init` container completed successfully
info "Checking status of '${DB_INIT_SERVICE}' service..."
DB_INIT_ID=$(docker compose $COMPOSE_FILES ps -a -q $DB_INIT_SERVICE)
if [ -z "$DB_INIT_ID" ]; then
    fail "Could not find the '${DB_INIT_SERVICE}' container. It may have failed to start."
fi

DB_INIT_EXIT_CODE=$(docker inspect "$DB_INIT_ID" -f '{{.State.ExitCode}}')
if [ "$DB_INIT_EXIT_CODE" -ne 0 ]; then
    fail "'${DB_INIT_SERVICE}' container exited with code ${DB_INIT_EXIT_CODE}. Check logs for errors: \n\n$(docker logs "$DB_INIT_ID")"
fi
success "'${DB_INIT_SERVICE}' completed successfully (Exit Code: 0)."

# Check 2: Verify the object store is healthy
info "Checking health of '${OBJECT_STORE_SERVICE}' service..."
OBJECT_STORE_ID=$(docker compose $COMPOSE_FILES ps -q $OBJECT_STORE_SERVICE)
if [ -z "$OBJECT_STORE_ID" ]; then
    fail "Could not find the '${OBJECT_STORE_SERVICE}' container. It may have failed to start."
fi
OBJECT_STORE_HEALTH=$(docker inspect "$OBJECT_STORE_ID" -f '{{.State.Health.Status}}')
if [ "$OBJECT_STORE_HEALTH" != "healthy" ]; then
    fail "'${OBJECT_STORE_SERVICE}' is '${OBJECT_STORE_HEALTH}', not healthy. Check logs for errors: \n\n$(docker logs "$OBJECT_STORE_ID")"
fi
success "'${OBJECT_STORE_SERVICE}' is healthy."

# Check 3: Verify PostgreSQL logs
info "Checking PostgreSQL logs for fatal errors..."
if docker compose $COMPOSE_FILES logs $POSTGRES_SERVICE | grep -q "FATAL:  role \"postgres\" does not exist"; then
    fail "FATAL error found in PostgreSQL logs. The race condition still exists."
fi
success "No fatal role errors found in PostgreSQL logs."

# Check 4: Verify the app server prepared the bucket (shared/storage/bootstrap.py)
info "Checking app-server logs for the object-store bootstrap..."
if ! docker compose $COMPOSE_FILES logs $APP_SERVER_SERVICE | grep -q "Object store ready"; then
    fail "Object-store bootstrap message not found in '${APP_SERVER_SERVICE}' logs."
fi
success "Bucket was created (private; objects are served by the app server)."

echo ""
info "------------------------------------------------"
success "All checks passed! The local production environment appears to be stable."
info "------------------------------------------------"

# Final step: bring down the test environment to save resources
info "Test complete. Bringing down the environment..."
docker compose $COMPOSE_FILES down
info "Done." 