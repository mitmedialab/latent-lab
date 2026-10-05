#!/bin/bash

# Exit immediately if a command exits with a non-zero status.
set -e

# --- Configuration ---
COMPOSE_FILES="-f docker-compose.base.yaml -f docker-compose.prod-local.yaml"
DB_INIT_SERVICE="db-init"
CREATE_BUCKETS_SERVICE="createbuckets"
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

# Check 2: Verify `createbuckets` container completed successfully
info "Checking status of '${CREATE_BUCKETS_SERVICE}' service..."
CREATE_BUCKETS_ID=$(docker compose $COMPOSE_FILES ps -a -q $CREATE_BUCKETS_SERVICE)
if [ -z "$CREATE_BUCKETS_ID" ]; then
    fail "Could not find the '${CREATE_BUCKETS_SERVICE}' container. It may have failed to start."
fi

CREATE_BUCKETS_EXIT_CODE=$(docker inspect "$CREATE_BUCKETS_ID" -f '{{.State.ExitCode}}')
if [ "$CREATE_BUCKETS_EXIT_CODE" -ne 0 ]; then
    fail "'${CREATE_BUCKETS_SERVICE}' container exited with code ${CREATE_BUCKETS_EXIT_CODE}. Check logs for errors: \n\n$(docker logs "$CREATE_BUCKETS_ID")"
fi
success "'${CREATE_BUCKETS_SERVICE}' completed successfully (Exit Code: 0)."

# Check 3: Verify PostgreSQL logs
info "Checking PostgreSQL logs for fatal errors..."
if docker compose $COMPOSE_FILES logs $POSTGRES_SERVICE | grep -q "FATAL:  role \"postgres\" does not exist"; then
    fail "FATAL error found in PostgreSQL logs. The race condition still exists."
fi
success "No fatal role errors found in PostgreSQL logs."

# Check 4: Verify Minio bucket creation logs
info "Checking Minio bucket creation logs for success message..."
if ! docker compose $COMPOSE_FILES logs $CREATE_BUCKETS_SERVICE | grep -q "Bucket created successfully"; then
    fail "Minio bucket success message not found in '${CREATE_BUCKETS_SERVICE}' logs."
fi
success "Minio bucket was created successfully."

echo ""
info "------------------------------------------------"
success "All checks passed! The local production environment appears to be stable."
info "------------------------------------------------"

# Final step: bring down the test environment to save resources
info "Test complete. Bringing down the environment..."
docker compose $COMPOSE_FILES down
info "Done." 