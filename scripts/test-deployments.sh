#!/usr/bin/env bash
# test-deployments.sh — test all 4 LatentLab deployment scenarios sequentially
# Pass criteria per scenario:
#   1. Health: GET http://localhost:<port>/health returns {"status":"ok"}
#   2. Sheets Upload: POST /upload/sheet with public Google Sheet CSV
#   3. CSV Upload: POST /upload/sheet with local test CSV
#   4. Folder Upload: POST /upload/folder with PDFs from local test folder
#   5. Algorithmic Mirror: POST /merge_social_media_files_to_sparse_csv with
#      Netflix/Tiktok/Youtube exports from local test folder
#
# The upload checks (3-5) read fixtures that are NOT part of this repository.
# Point LL_TEST_DATA_DIR at a directory laid out as below (default: test_data/
# at the repo root); a check whose fixture is absent is SKIPPED, not failed.
# SHEETS_TEST_URL overrides the public Google Sheet used by check 2.
#
# Runs sequentially to avoid host-port collisions (Docker Compose appends, not
# replaces, port lists when merging files — parallel runs fight over 5432/9000).
# Each scenario uses a distinct port range so it never conflicts with the user's
# own running services either.
set -u -o pipefail

# ── Config ─────────────────────────────────────────────────────────────────────
# TIMEOUT applies to the health-check polling window *after* docker compose up
# returns — build time is excluded so you never race against image pulls.
TIMEOUT=${TIMEOUT:-180}

SHEETS_TEST_URL="${SHEETS_TEST_URL:-https://docs.google.com/spreadsheets/d/1TzVch5GeGK9EuBoj2aTHpRtn9jINHXAKSDvvB6T5Y6Q/edit?gid=1342167770#gid=1342167770}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_DIR="$SCRIPT_DIR/.test-logs"

# Local fixtures used by the upload feature tests. Bring your own: none ship
# with the repo. A relative LL_TEST_DATA_DIR is resolved against the repo root.
LL_TEST_DATA_DIR="${LL_TEST_DATA_DIR:-test_data}"
case "$LL_TEST_DATA_DIR" in
  /*) ;;
  *) LL_TEST_DATA_DIR="$REPO_ROOT/$LL_TEST_DATA_DIR" ;;
esac
CSV_FIXTURE="$LL_TEST_DATA_DIR/test_upload_data_metadata.csv"
FOLDER_FIXTURE="$LL_TEST_DATA_DIR/Test-PhD_Reading_List_Documents"
MIRROR_NETFLIX="$LL_TEST_DATA_DIR/Test/Netflix/NetflixViewingHistory.csv"
MIRROR_TIKTOK="$LL_TEST_DATA_DIR/Test/Tiktok/Watch History.txt"
MIRROR_YOUTUBE="$LL_TEST_DATA_DIR/Test/Youtube/watch-history.json"

RUN_ID="$$"
PROJECT_DEV="test-ll-dev-${RUN_ID}"
PROJECT_LP="test-ll-lp-${RUN_ID}"
PROJECT_PX="test-ll-px-${RUN_ID}"
PROJECT_CL="test-ll-cl-${RUN_ID}"

SCRATCH="$(mktemp -d)"

# ── Colours ────────────────────────────────────────────────────────────────────
if [[ -t 1 ]]; then
  GRN='\033[0;32m'; RED='\033[0;31m'; YLW='\033[0;33m'; RST='\033[0m'
else
  GRN=''; RED=''; YLW=''; RST=''
fi

# ── Cleanup on EXIT / Ctrl-C ───────────────────────────────────────────────────
cleanup() {
  echo ""
  echo "[cleanup] tearing down all test compose projects..."

  local envf
  # dev
  envf="$SCRATCH/dev/.env"
  [[ -f "$envf" ]] && docker compose \
    --profile local-storage \
    -f "$REPO_ROOT/docker-compose.yaml" \
    -f "$SCRATCH/dev/override.yaml" \
    -p "$PROJECT_DEV" --env-file "$envf" \
    down --remove-orphans --volumes 2>/dev/null || true

  # local-prod
  envf="$SCRATCH/lp/.env"
  [[ -f "$envf" ]] && docker compose \
    -f "$REPO_ROOT/docker-compose.base.yaml" \
    -f "$REPO_ROOT/docker-compose.prod-local.yaml" \
    -f "$SCRATCH/lp/override.yaml" \
    -p "$PROJECT_LP" --env-file "$envf" \
    down --remove-orphans --volumes 2>/dev/null || true

  # proxy
  envf="$SCRATCH/px/.env"
  [[ -f "$envf" ]] && docker compose \
    -f "$REPO_ROOT/docker-compose.base.yaml" \
    -f "$REPO_ROOT/docker-compose.prod-proxy.yaml" \
    -f "$SCRATCH/px/override.yaml" \
    -p "$PROJECT_PX" --env-file "$envf" \
    down --remove-orphans --volumes 2>/dev/null || true

  # cloud
  envf="$SCRATCH/cl/.env"
  [[ -f "$envf" ]] && [[ -f "$SCRATCH/cl/override.yaml" ]] && \
    docker compose \
      -f "$REPO_ROOT/docker-compose.cloud.yaml" \
      -f "$SCRATCH/cl/override.yaml" \
      -p "$PROJECT_CL" --env-file "$envf" \
      down --remove-orphans --volumes 2>/dev/null || true

  # Belt-and-suspenders: remove stray containers from this run
  docker ps -a --format '{{.Names}}' 2>/dev/null \
    | grep -- "-${RUN_ID}" \
    | xargs -r docker rm -f 2>/dev/null || true

  rm -rf "$SCRATCH"
}
trap cleanup EXIT

# ── JWT helper (HS256, for test auth) ─────────────────────────────────────────
# Produces a NextAuth-compatible JWT signed with AUTH_SECRET.
# The app server auto-creates a user on first request when the email is new.
create_jwt() {
  local secret="$1"
  local now exp header payload signing_input sig
  now=$(date +%s)
  exp=$((now + 3600))
  header=$(printf '{"alg":"HS256","typ":"JWT"}' | base64 | tr '+/' '-_' | tr -d '=\n')
  payload=$(printf '{"sub":"1","email":"test@example.com","name":"Test User","iat":%d,"exp":%d}' \
    "$now" "$exp" | base64 | tr '+/' '-_' | tr -d '=\n')
  signing_input="${header}.${payload}"
  sig=$(printf '%s' "$signing_input" | openssl dgst -sha256 -hmac "$secret" -binary \
    | base64 | tr '+/' '-_' | tr -d '=\n')
  printf '%s.%s.%s' "$header" "$payload" "$sig"
}

# Slugs are timestamp + RANDOM so back-to-back tests in the same scenario can't
# collide on the unique `slug` column in the datasets table.
unique_slug() {
  printf '%s-%s-%s' "$1" "$(date +%s)" "$RANDOM"
}

# ── Google Sheets upload test ──────────────────────────────────────────────────
# Fetches the sheet as CSV via the public export URL (no Google credentials
# needed), then POSTs it to /upload/sheet with a forged test JWT.
test_sheets_upload() {
  local app_port="$1" log="$2" auth_secret="$3"
  local sheet_id gid csv_export_url csv_string jwt_token slug body upload_resp

  echo "[sheets] testing Google Sheets upload via port ${app_port}..." >> "$log"

  # Derive CSV export URL from the sheets URL (public sheets, no creds needed)
  sheet_id=$(python3 -c "
import sys, re
m = re.search(r'/spreadsheets/d/([^/]+)', sys.argv[1])
print(m.group(1) if m else '')
" "$SHEETS_TEST_URL" 2>>"$log" || true)
  gid=$(python3 -c "
import sys, re
m = re.search(r'gid=(\d+)', sys.argv[1])
print(m.group(1) if m else '0')
" "$SHEETS_TEST_URL" 2>>"$log" || true)

  if [[ -z "$sheet_id" ]]; then
    echo "[sheets] FAIL: could not parse sheet ID from URL" >> "$log"
    return 1
  fi

  csv_export_url="https://docs.google.com/spreadsheets/d/${sheet_id}/export?format=csv&gid=${gid}"
  echo "[sheets] fetching CSV from export URL (gid=${gid})..." >> "$log"

  csv_string=$(curl -sfL --max-time 30 "$csv_export_url" 2>>"$log" || true)
  if [[ -z "$csv_string" ]]; then
    echo "[sheets] FAIL: could not fetch CSV from public export URL" >> "$log"
    return 1
  fi
  echo "[sheets] CSV fetch PASS ($(echo "$csv_string" | wc -l | tr -d ' ') rows)" >> "$log"

  jwt_token=$(create_jwt "$auth_secret")
  slug=$(unique_slug "test-sheets")

  body=$(printf '%s' "$csv_string" | python3 -c \
    "import json,sys; s=sys.argv[1]; c=sys.stdin.read(); print(json.dumps({'name':'Test Sheets Upload','slug':s,'description':'Automated Google Sheets upload test','public':False,'topics':[],'csv_string':c,'field_map':{}}))" \
    "$slug" 2>>"$log" || true)
  if [[ -z "$body" ]]; then
    echo "[sheets] FAIL: could not build JSON body" >> "$log"
    return 1
  fi

  upload_resp=$(curl -sf --max-time 30 \
    -X POST \
    -H "Content-Type: application/json" \
    -H "Authorization: Bearer ${jwt_token}" \
    -d "$body" \
    "http://localhost:${app_port}/upload/sheet" 2>>"$log" || true)

  if [[ "$upload_resp" == "true" ]]; then
    echo "[sheets] upload PASS (dataset record created)" >> "$log"
    return 0
  fi
  echo "[sheets] FAIL at upload (response: ${upload_resp:0:300})" >> "$log"
  return 1
}

# ── Local CSV upload test ──────────────────────────────────────────────────────
# Same /upload/sheet endpoint as Google Sheets; client just reads the CSV from
# disk instead of a public sheet export.
test_csv_upload() {
  local app_port="$1" log="$2" auth_secret="$3"
  local jwt_token slug body upload_resp

  echo "[csv] testing local CSV upload via port ${app_port}..." >> "$log"

  if [[ ! -f "$CSV_FIXTURE" ]]; then
    echo "[csv] SKIP: CSV fixture not found at $CSV_FIXTURE" >> "$log"
    return 2
  fi

  jwt_token=$(create_jwt "$auth_secret")
  slug=$(unique_slug "test-csv")

  body=$(python3 -c "
import json, sys
with open(sys.argv[1], encoding='utf-8') as f:
    csv_string = f.read()
print(json.dumps({
    'name': 'Test CSV Upload',
    'slug': sys.argv[2],
    'description': 'Automated local CSV upload test',
    'public': False,
    'topics': [],
    'csv_string': csv_string,
    'field_map': {},
}))
" "$CSV_FIXTURE" "$slug" 2>>"$log" || true)
  if [[ -z "$body" ]]; then
    echo "[csv] FAIL: could not build JSON body" >> "$log"
    return 1
  fi

  upload_resp=$(curl -sf --max-time 30 \
    -X POST \
    -H "Content-Type: application/json" \
    -H "Authorization: Bearer ${jwt_token}" \
    -d "$body" \
    "http://localhost:${app_port}/upload/sheet" 2>>"$log" || true)

  if [[ "$upload_resp" == "true" ]]; then
    echo "[csv] upload PASS (dataset record created)" >> "$log"
    return 0
  fi
  echo "[csv] FAIL at upload (response: ${upload_resp:0:300})" >> "$log"
  return 1
}

# ── Folder upload test ─────────────────────────────────────────────────────────
# /upload/folder is multipart with files[] + creation_dates[]. The test env has
# OCR_PARSING=false, which limits the server-side allow-list to .pdf and .txt;
# we send only PDFs from the fixture folder so PNGs don't get rejected.
test_folder_upload() {
  local app_port="$1" log="$2" auth_secret="$3"
  local jwt_token slug now_ms resp http_status body_file

  echo "[folder] testing folder upload via port ${app_port}..." >> "$log"

  if [[ ! -d "$FOLDER_FIXTURE" ]]; then
    echo "[folder] SKIP: folder fixture not found at $FOLDER_FIXTURE" >> "$log"
    return 2
  fi

  local pdf_files=()
  while IFS= read -r -d '' f; do pdf_files+=("$f"); done \
    < <(find "$FOLDER_FIXTURE" -maxdepth 1 -type f -iname "*.pdf" -print0)

  if [[ ${#pdf_files[@]} -eq 0 ]]; then
    echo "[folder] SKIP: no .pdf files in fixture folder" >> "$log"
    return 2
  fi

  jwt_token=$(create_jwt "$auth_secret")
  slug=$(unique_slug "test-folder")
  now_ms=$(($(date +%s) * 1000))

  local curl_args=(
    -s --max-time 120
    -o "$SCRATCH/folder_resp.json"
    -w "%{http_code}"
    -X POST
    -H "Authorization: Bearer ${jwt_token}"
    -F "slug=${slug}"
    -F "name=Test Folder Upload"
    -F "description=Automated folder upload test"
    -F "public=false"
  )
  for f in "${pdf_files[@]}"; do
    curl_args+=( -F "files=@${f}" )
    curl_args+=( -F "creation_dates=${now_ms}" )
  done

  http_status=$(curl "${curl_args[@]}" \
    "http://localhost:${app_port}/upload/folder" 2>>"$log" || echo "000")
  body_file="$SCRATCH/folder_resp.json"
  resp="$( [[ -f "$body_file" ]] && head -c 500 "$body_file" || echo '')"

  if [[ "$http_status" == "201" ]] && echo "$resp" | grep -q '"success"'; then
    echo "[folder] upload PASS (${#pdf_files[@]} files, status=${http_status})" >> "$log"
    return 0
  fi
  echo "[folder] FAIL (status=${http_status}, response: ${resp:0:300})" >> "$log"
  return 1
}

# ── Algorithmic Mirror upload test ─────────────────────────────────────────────
# /merge_social_media_files_to_sparse_csv accepts netflix/tiktok/youtube exports,
# merges them into a CSV, then internally calls upload_sheet — which returns the
# literal `true` on success, so we can reuse the same response check.
test_algorithmic_mirror() {
  local app_port="$1" log="$2" auth_secret="$3"
  local jwt_token slug resp

  echo "[mirror] testing algorithmic mirror upload via port ${app_port}..." >> "$log"

  local f
  for f in "$MIRROR_NETFLIX" "$MIRROR_TIKTOK" "$MIRROR_YOUTUBE"; do
    if [[ ! -f "$f" ]]; then
      echo "[mirror] SKIP: missing fixture $f" >> "$log"
      return 2
    fi
  done

  jwt_token=$(create_jwt "$auth_secret")
  slug=$(unique_slug "test-mirror")

  resp=$(curl -sf --max-time 60 \
    -X POST \
    -H "Authorization: Bearer ${jwt_token}" \
    -F "slug=${slug}" \
    -F "netflix=@${MIRROR_NETFLIX}" \
    -F "tiktok=@${MIRROR_TIKTOK}" \
    -F "youtube=@${MIRROR_YOUTUBE}" \
    "http://localhost:${app_port}/merge_social_media_files_to_sparse_csv" \
    2>>"$log" || true)

  if [[ "$resp" == "true" ]]; then
    echo "[mirror] upload PASS" >> "$log"
    return 0
  fi
  echo "[mirror] FAIL (response: ${resp:0:300})" >> "$log"
  return 1
}

# ── Upload-test orchestrator ───────────────────────────────────────────────────
# Runs all four feature tests against $app_port and writes their per-test
# results (PASS|<sec> / FAIL|<sec> / SKIP|0) to the four passed file paths.
# Skips everything (SKIP|0) if the scenario's health check did not pass. A
# test returns 0 = pass, 2 = skipped (its fixture is absent), anything else =
# fail.
record_result() {
  local rc="$1" started="$2" result_file="$3"
  case "$rc" in
    0) echo "PASS|$((SECONDS - started))" > "$result_file" ;;
    2) echo "SKIP|0" > "$result_file" ;;
    *) echo "FAIL|$((SECONDS - started))" > "$result_file" ;;
  esac
}

run_upload_tests() {
  local app_port="$1" log="$2" auth_secret="$3" health_passed="$4"
  local rf_sheets="$5" rf_csv="$6" rf_folder="$7" rf_mirror="$8"

  if [[ "$health_passed" != "true" ]]; then
    echo "[uploads] SKIP — health check did not pass" >> "$log"
    echo "SKIP|0" > "$rf_sheets"
    echo "SKIP|0" > "$rf_csv"
    echo "SKIP|0" > "$rf_folder"
    echo "SKIP|0" > "$rf_mirror"
    return
  fi

  local t0 rc
  t0=$SECONDS
  rc=0
  test_sheets_upload "$app_port" "$log" "$auth_secret" || rc=$?
  record_result "$rc" "$t0" "$rf_sheets"

  t0=$SECONDS
  rc=0
  test_csv_upload "$app_port" "$log" "$auth_secret" || rc=$?
  record_result "$rc" "$t0" "$rf_csv"

  t0=$SECONDS
  rc=0
  test_folder_upload "$app_port" "$log" "$auth_secret" || rc=$?
  record_result "$rc" "$t0" "$rf_folder"

  t0=$SECONDS
  rc=0
  test_algorithmic_mirror "$app_port" "$log" "$auth_secret" || rc=$?
  record_result "$rc" "$t0" "$rf_mirror"
}

# ── Prerequisites ──────────────────────────────────────────────────────────────
check_prereqs() {
  local ok=1
  for cmd in docker curl openssl python3 find; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
      echo "ERROR: required tool not found: $cmd" >&2; ok=0
    fi
  done
  if ! docker info >/dev/null 2>&1; then
    echo "ERROR: Docker daemon is not running" >&2; ok=0
  fi
  [[ $ok -eq 1 ]] || exit 1
}

ensure_mount_dirs() {
  mkdir -p "$REPO_ROOT/datasets" "$REPO_ROOT/processing_server/tmp"
}

# ── Test env file ──────────────────────────────────────────────────────────────
# AI_PROVIDER=openai prevents the Ollama startup script from trying to pull
# models (it checks AI_PROVIDER; if not "ollama" it skips the pull).
# The health endpoint never calls the AI provider, so no real key is needed.
write_base_env() {
  local envfile="$1" app_port="${2:-8000}" ws_port="${3:-8765}"
  local secret
  secret="$(openssl rand -hex 32 2>/dev/null || echo "ci-placeholder-secret-do-not-use")"
  cat > "$envfile" <<EOF
AUTH_SECRET=${secret}
AI_PROVIDER=openai
OPENAI_API_KEY=test-key-health-check-only
AZURE_OPENAI_API_KEY=
AZURE_OPENAI_BASE_URL=
AZURE_OPENAI_API_VERSION=
DB_LOCAL=true
DB_HOST=postgres
DB_PORT=5432
DB_USER=postgres
DB_PASSWORD=postgres
DB_NAME=latentlab
OBJECT_STORAGE_TYPE=minio
STORAGE_NAME=latent-lab-dataset-bucket
STORAGE_USER=minioadmin
STORAGE_PASSWORD=minioadmin
STORAGE_SSL_MODE=false
DATASETS_PATH=
CHAT_MODEL=gpt-4o-mini
EMBEDDING_MODEL=text-embedding-ada-002
OLLAMA_BASE_URL=http://ollama:11434
OLLAMA_MAX_REQUESTS_PER_MINUTE=10
OLLAMA_NUM_PARALLEL=1
OLLAMA_CHAT_CTX=2048
NEXTAUTH_URL=http://localhost:3000
NEXT_PUBLIC_API_URL=http://localhost:${app_port}
NEXT_PUBLIC_WEBSOCKET_URL=ws://localhost:${ws_port}
IMAGE_PROVIDER=
OPENAI_IMAGE_MODEL=
AZURE_OPENAI_IMAGE_MODEL=
VISION_PROVIDER=openai
VISION_EMBEDDING_MODEL=
TMDB_API_TOKEN=
YOUTUBE_API_KEY=
SENDGRID_API_KEY=
GOOGLE_APPLICATION_CREDENTIALS_JSON=
PARSER_EMBEDS=false
PARSER_VISION_EMBEDS=false
OCR_PARSING=false
TOPIC_MODE=top_down
CLUSTERING_METHOD=hdbscan
NEXT_PUBLIC_MAX_UPLOAD_ROWS=5000
NEXT_PUBLIC_MIN_UPLOAD_ROWS=75
NEXT_PUBLIC_MAX_UPLOAD_FILES=10
NEXT_PUBLIC_MIN_UPLOAD_FILES=1
DB_CONNECTION_NAME=
DB_IP_TYPE=public
EOF
}

# ── Health poller ──────────────────────────────────────────────────────────────
# Deadline is an absolute $SECONDS value set by the caller AFTER up -d returns,
# so build/pull time never eats into the health-check window.
wait_for_health() {
  local port="$1" deadline="$2" log="$3"
  while [[ $SECONDS -lt $deadline ]]; do
    local body
    body="$(curl -sf --max-time 5 "http://localhost:${port}/health" 2>>"$log" || true)"
    if echo "$body" | grep -q '"ok"'; then
      return 0
    fi
    sleep 5
  done
  return 1
}

# ── Shared teardown helper (called at end of each scenario) ───────────────────
teardown_scenario() {
  local log="$1"; shift   # remaining args are compose flags
  { cd "$REPO_ROOT" && docker compose "$@" down --remove-orphans --volumes 2>&1; } \
    >> "$log" 2>&1 || true
}

# Helper: run upload tests for a scenario after health check finishes.
# Reads AUTH_SECRET from the scenario's .env so the JWT we forge matches the
# server's verification key.
do_uploads_for_scenario() {
  local app_port="$1" log="$2" envfile="$3" health_result="$4" result_dir="$5"
  local auth_secret health_passed="false"
  [[ "$health_result" == "PASS" ]] && health_passed="true"
  auth_secret=$(grep '^AUTH_SECRET=' "$envfile" | head -1 | cut -d= -f2-)
  run_upload_tests "$app_port" "$log" "$auth_secret" "$health_passed" \
    "$result_dir/sheets" "$result_dir/csv" "$result_dir/folder" "$result_dir/mirror"
}

# === AUTO-GENERATED TEST FUNCTIONS START ===
# Test functions written here by the feature-test-suggester bot.
# DO NOT EDIT BY HAND — changes outside the markers will be lost on the next bot run.
# === AUTO-GENERATED TEST FUNCTIONS END ===

# ── SCENARIO 1: Development ────────────────────────────────────────────────────
scenario_dev() {
  local result_dir="$1"
  mkdir -p "$result_dir"
  local log="$LOG_DIR/development.log"
  local wall_start=$SECONDS
  local dir="$SCRATCH/dev"
  mkdir -p "$dir"

  write_base_env "$dir/.env" 18000 18765

  # Port offsets: 18xxx / 19xxx / 21xxx
  # container_name overrides prevent clashes with any existing latentlab stack.
  # `ports: !override` replaces the base port maps (Compose otherwise appends
  # them, which would re-bind 5432/9000/8000/8765 from the base compose file
  # and collide with the user's running stack or `next dev` server).
  cat > "$dir/override.yaml" <<'YAML'
services:
  postgres:
    container_name: test-ll-dev-postgres
    ports: !override ["15432:5432"]
  minio:
    container_name: test-ll-dev-minio
    ports: !override ["19000:9000","19001:9001"]
  createbuckets:
    container_name: test-ll-dev-createbuckets
  db-init:
    container_name: test-ll-dev-db-init
  app-server:
    container_name: test-ll-dev-app
    ports: !override ["18000:8000"]
  processing-server:
    container_name: test-ll-dev-proc
    ports: !override ["18765:8765","18766:8766"]
  ollama:
    container_name: test-ll-dev-ollama
    ports: !override ["21434:11434"]
YAML

  local compose_flags=(
    --profile local-storage
    -f "$REPO_ROOT/docker-compose.yaml"
    -f "$dir/override.yaml"
    -p "$PROJECT_DEV"
    --env-file "$dir/.env"
  )

  echo "=== [dev] start $(date) ===" >> "$log"
  { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" up --build -d 2>&1; } >> "$log" 2>&1
  local up_rc=$?

  local result="FAIL"
  if [[ $up_rc -eq 0 ]]; then
    local deadline=$((SECONDS + TIMEOUT))
    echo "[dev] up succeeded; health polling ports 18000 and 18766 for up to ${TIMEOUT}s..." >> "$log"
    if wait_for_health 18000 "$deadline" "$log" && wait_for_health 18766 "$deadline" "$log"; then
      result="PASS"
      echo "[dev] health PASS" >> "$log"
    else
      echo "[dev] health check timed out after ${TIMEOUT}s" >> "$log"
      { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" ps --all 2>&1; } >> "$log" 2>&1 || true
      { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" logs --no-color --tail 100 2>&1; } >> "$log" 2>&1 || true
    fi
  else
    echo "[dev] compose up failed (rc=${up_rc})" >> "$log"
  fi

  do_uploads_for_scenario 18000 "$log" "$dir/.env" "$result" "$result_dir"

  if [[ "$result" == "PASS" ]]; then
    # === AUTO-GENERATED TESTS START (dev) ===
    # === AUTO-GENERATED TESTS END (dev) ===
    :
  fi

  [[ "$result" == "PASS" ]] && echo "[dev] PASS" >> "$log"
  teardown_scenario "$log" "${compose_flags[@]}"
  echo "${result}|$((SECONDS - wall_start))" > "$result_dir/health"
}

# ── SCENARIO 2: Local Production ──────────────────────────────────────────────
scenario_local_prod() {
  local result_dir="$1"
  mkdir -p "$result_dir"
  local log="$LOG_DIR/local-production.log"
  local wall_start=$SECONDS
  local dir="$SCRATCH/lp"
  mkdir -p "$dir"

  write_base_env "$dir/.env" 28000 28765

  # Port offsets: 28xxx / 29xxx / 23xxx
  cat > "$dir/override.yaml" <<'YAML'
services:
  postgres:
    container_name: test-ll-lp-postgres
    ports: !override ["25432:5432"]
  minio:
    container_name: test-ll-lp-minio
    ports: !override ["29000:9000","29001:9001"]
  createbuckets:
    container_name: test-ll-lp-createbuckets
  db-init:
    container_name: test-ll-lp-db-init
  app-server:
    container_name: test-ll-lp-app
    ports: !override ["28000:8000"]
  processing-server:
    container_name: test-ll-lp-proc
    ports: !override ["28765:8765","28766:8766"]
  client:
    container_name: test-ll-lp-client
    ports: !override ["23000:3000"]
  ollama:
    container_name: test-ll-lp-ollama
YAML

  local compose_flags=(
    -f "$REPO_ROOT/docker-compose.base.yaml"
    -f "$REPO_ROOT/docker-compose.prod-local.yaml"
    -f "$dir/override.yaml"
    -p "$PROJECT_LP"
    --env-file "$dir/.env"
  )

  echo "=== [local-prod] start $(date) ===" >> "$log"
  { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" up --build -d 2>&1; } >> "$log" 2>&1
  local up_rc=$?

  local result="FAIL"
  if [[ $up_rc -eq 0 ]]; then
    local deadline=$((SECONDS + TIMEOUT))
    echo "[local-prod] up succeeded; health polling ports 28000 and 28766 for up to ${TIMEOUT}s..." >> "$log"
    if wait_for_health 28000 "$deadline" "$log" && wait_for_health 28766 "$deadline" "$log"; then
      result="PASS"
      echo "[local-prod] PASS" >> "$log"
    else
      echo "[local-prod] health check timed out after ${TIMEOUT}s" >> "$log"
      { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" ps --all 2>&1; } >> "$log" 2>&1 || true
      { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" logs --no-color --tail 100 2>&1; } >> "$log" 2>&1 || true
    fi
  else
    echo "[local-prod] compose up failed (rc=${up_rc})" >> "$log"
  fi

  do_uploads_for_scenario 28000 "$log" "$dir/.env" "$result" "$result_dir"

  if [[ "$result" == "PASS" ]]; then
    # === AUTO-GENERATED TESTS START (local_prod) ===
    # === AUTO-GENERATED TESTS END (local_prod) ===
    :
  fi

  teardown_scenario "$log" "${compose_flags[@]}"
  echo "${result}|$((SECONDS - wall_start))" > "$result_dir/health"
}

# ── SCENARIO 3: Proxy Deployment ──────────────────────────────────────────────
scenario_proxy() {
  local result_dir="$1"
  mkdir -p "$result_dir"
  local log="$LOG_DIR/proxy-deployment.log"
  local wall_start=$SECONDS
  local dir="$SCRATCH/px"
  mkdir -p "$dir"

  write_base_env "$dir/.env" 38000 38765

  # Port offsets: 38xxx / 39xxx / 33xxx
  cat > "$dir/override.yaml" <<'YAML'
services:
  postgres:
    container_name: test-ll-px-postgres
    ports: !override ["35432:5432"]
  minio:
    container_name: test-ll-px-minio
    ports: !override ["39000:9000","39001:9001"]
  createbuckets:
    container_name: test-ll-px-createbuckets
  db-init:
    container_name: test-ll-px-db-init
  app-server:
    container_name: test-ll-px-app
    ports: !override ["38000:8000"]
  processing-server:
    container_name: test-ll-px-proc
    ports: !override ["38765:8765","38766:8766"]
  client:
    container_name: test-ll-px-client
    ports: !override ["33000:3000"]
  ollama:
    container_name: test-ll-px-ollama
YAML

  local compose_flags=(
    -f "$REPO_ROOT/docker-compose.base.yaml"
    -f "$REPO_ROOT/docker-compose.prod-proxy.yaml"
    -f "$dir/override.yaml"
    -p "$PROJECT_PX"
    --env-file "$dir/.env"
  )

  echo "=== [proxy] start $(date) ===" >> "$log"
  { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" up --build -d 2>&1; } >> "$log" 2>&1
  local up_rc=$?

  local result="FAIL"
  if [[ $up_rc -eq 0 ]]; then
    local deadline=$((SECONDS + TIMEOUT))
    echo "[proxy] up succeeded; health polling ports 38000 and 38766 for up to ${TIMEOUT}s..." >> "$log"
    if wait_for_health 38000 "$deadline" "$log" && wait_for_health 38766 "$deadline" "$log"; then
      result="PASS"
      echo "[proxy] PASS" >> "$log"
    else
      echo "[proxy] health check timed out after ${TIMEOUT}s" >> "$log"
      { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" ps --all 2>&1; } >> "$log" 2>&1 || true
      { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" logs --no-color --tail 100 2>&1; } >> "$log" 2>&1 || true
    fi
  else
    echo "[proxy] compose up failed (rc=${up_rc})" >> "$log"
  fi

  do_uploads_for_scenario 38000 "$log" "$dir/.env" "$result" "$result_dir"

  if [[ "$result" == "PASS" ]]; then
    # === AUTO-GENERATED TESTS START (proxy) ===
    # === AUTO-GENERATED TESTS END (proxy) ===
    :
  fi

  teardown_scenario "$log" "${compose_flags[@]}"
  echo "${result}|$((SECONDS - wall_start))" > "$result_dir/health"
}

# ── SCENARIO 4: Cloud Deployment ──────────────────────────────────────────────
# SKIP unless GOOGLE_APPLICATION_CREDENTIALS_JSON is set in the caller's env.
scenario_cloud() {
  local result_dir="$1"
  mkdir -p "$result_dir"
  local log="$LOG_DIR/cloud-deployment.log"
  local wall_start=$SECONDS

  if [[ -z "${GOOGLE_APPLICATION_CREDENTIALS_JSON:-}" ]]; then
    echo "SKIP|0" > "$result_dir/health"
    echo "SKIP|0" > "$result_dir/sheets"
    echo "SKIP|0" > "$result_dir/csv"
    echo "SKIP|0" > "$result_dir/folder"
    echo "SKIP|0" > "$result_dir/mirror"
    {
      echo "=== Cloud-Deployment: SKIP — GOOGLE_APPLICATION_CREDENTIALS_JSON not set ==="
      echo "Export GOOGLE_APPLICATION_CREDENTIALS_JSON, DB_CONNECTION_NAME, DB_USER,"
      echo "DB_PASSWORD, DB_NAME, STORAGE_NAME and re-run to test cloud deployment."
    } > "$log"
    return 0
  fi

  local dir="$SCRATCH/cl"
  mkdir -p "$dir"

  local secret
  secret="$(openssl rand -hex 32 2>/dev/null || echo "ci-placeholder-secret")"
  cat > "$dir/.env" <<EOF
AUTH_SECRET=${secret}
GOOGLE_APPLICATION_CREDENTIALS_JSON=${GOOGLE_APPLICATION_CREDENTIALS_JSON}
DB_LOCAL=false
DB_USER=${DB_USER:-}
DB_PASSWORD=${DB_PASSWORD:-}
DB_NAME=${DB_NAME:-}
DB_CONNECTION_NAME=${DB_CONNECTION_NAME:-}
DB_IP_TYPE=${DB_IP_TYPE:-public}
OBJECT_STORAGE_TYPE=gcp
STORAGE_NAME=${STORAGE_NAME:-}
AI_PROVIDER=openai
OPENAI_API_KEY=${OPENAI_API_KEY:-test-key-health-check-only}
AZURE_OPENAI_API_KEY=
AZURE_OPENAI_BASE_URL=
AZURE_OPENAI_API_VERSION=
CHAT_MODEL=${CHAT_MODEL:-gpt-4o-mini}
EMBEDDING_MODEL=${EMBEDDING_MODEL:-text-embedding-ada-002}
NEXTAUTH_URL=http://localhost:43000
NEXT_PUBLIC_API_URL=http://localhost:48000
NEXT_PUBLIC_WEBSOCKET_URL=ws://localhost:48765
IMAGE_PROVIDER=
OPENAI_IMAGE_MODEL=
AZURE_OPENAI_IMAGE_MODEL=
VISION_PROVIDER=openai
VISION_EMBEDDING_MODEL=
SENDGRID_API_KEY=
TMDB_API_TOKEN=
YOUTUBE_API_KEY=
NEXT_PUBLIC_MAX_UPLOAD_ROWS=5000
NEXT_PUBLIC_MIN_UPLOAD_ROWS=75
NEXT_PUBLIC_MAX_UPLOAD_FILES=10
NEXT_PUBLIC_MIN_UPLOAD_FILES=1
EOF

  # Port offsets: 48xxx / 43xxx
  cat > "$dir/override.yaml" <<'YAML'
services:
  app-server:
    container_name: test-ll-cl-app
    ports: !override ["48000:8000"]
  processing-server:
    container_name: test-ll-cl-proc
    ports: !override ["48765:8765","48766:8766"]
  client:
    container_name: test-ll-cl-client
    ports: !override ["43000:3000"]
  db-init:
    container_name: test-ll-cl-db-init
  db-migrate:
    container_name: test-ll-cl-db-migrate
YAML

  local compose_flags=(
    -f "$REPO_ROOT/docker-compose.cloud.yaml"
    -f "$dir/override.yaml"
    -p "$PROJECT_CL"
    --env-file "$dir/.env"
  )

  echo "=== [cloud] start $(date) ===" >> "$log"
  { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" up --build -d 2>&1; } >> "$log" 2>&1
  local up_rc=$?

  local result="FAIL"
  if [[ $up_rc -eq 0 ]]; then
    local deadline=$((SECONDS + TIMEOUT))
    echo "[cloud] up succeeded; health polling ports 48000 and 48766 for up to ${TIMEOUT}s..." >> "$log"
    if wait_for_health 48000 "$deadline" "$log" && wait_for_health 48766 "$deadline" "$log"; then
      result="PASS"
      echo "[cloud] PASS" >> "$log"
    else
      echo "[cloud] health check timed out after ${TIMEOUT}s" >> "$log"
      { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" ps --all 2>&1; } >> "$log" 2>&1 || true
      { cd "$REPO_ROOT" && docker compose "${compose_flags[@]}" logs --no-color --tail 100 2>&1; } >> "$log" 2>&1 || true
    fi
  else
    echo "[cloud] compose up failed (rc=${up_rc})" >> "$log"
  fi

  do_uploads_for_scenario 48000 "$log" "$dir/.env" "$result" "$result_dir"

  if [[ "$result" == "PASS" ]]; then
    # === AUTO-GENERATED TESTS START (cloud) ===
    # === AUTO-GENERATED TESTS END (cloud) ===
    :
  fi

  teardown_scenario "$log" "${compose_flags[@]}"
  echo "${result}|$((SECONDS - wall_start))" > "$result_dir/health"
}

# ── Report ─────────────────────────────────────────────────────────────────────
print_report() {
  local results_root="$1"
  local -a keys=("dev" "lp" "px" "cl")
  local -a names=("Development" "Local Production" "Proxy Deployment" "Cloud Deployment")
  local -a logfiles=("development" "local-production" "proxy-deployment" "cloud-deployment")
  local -a sub_keys=("health" "sheets" "csv" "folder" "mirror")
  local -a sub_labels=(
    "    Health Check"
    "    Sheets Upload"
    "    CSV Upload"
    "    Folder Upload"
    "    Algorithmic Mirror"
  )

  echo ""
  echo "──────────────────────────────────────────────────────────────────────────"
  printf "  %-32s  %-6s  %-10s  %s\n" "TEST" "RESULT" "DURATION" "LOG"
  echo "──────────────────────────────────────────────────────────────────────────"

  local overall=0 i j
  for i in 0 1 2 3; do
    local key="${keys[$i]}"
    local name="${names[$i]}"
    local log="$LOG_DIR/${logfiles[$i]}.log"
    local dir="$results_root/$key"

    echo ""
    echo "  ${name}"

    for j in 0 1 2 3 4; do
      local sub="${sub_keys[$j]}"
      local label="${sub_labels[$j]}"
      local rf="$dir/$sub"
      local result="FAIL" duration="-"
      if [[ -f "$rf" ]]; then
        IFS='|' read -r result raw_dur < "$rf"
        [[ "$result" == "SKIP" ]] && duration="-" || duration="${raw_dur}s"
      fi

      local colour="$RED"
      [[ "$result" == "PASS" ]] && colour="$GRN"
      [[ "$result" == "SKIP" ]] && colour="$YLW"

      printf "  %-32s  ${colour}%-6s${RST}  %-10s  %s\n" \
        "$label" "$result" "$duration" "$log"

      [[ "$result" == "FAIL" ]] && overall=1
    done
  done

  echo "──────────────────────────────────────────────────────────────────────────"
  return $overall
}

# ── Main ───────────────────────────────────────────────────────────────────────
main() {
  check_prereqs
  ensure_mount_dirs
  mkdir -p "$LOG_DIR"

  echo "Running 4 scenarios sequentially (health timeout=${TIMEOUT}s each, run_id=${RUN_ID})"
  echo "Each scenario also exercises 4 upload features against its app-server."
  echo "Logs → $LOG_DIR"
  echo ""

  local results_root="$SCRATCH/results"
  mkdir -p "$results_root/dev" "$results_root/lp" "$results_root/px" "$results_root/cl"

  echo "[1/4] Development..."
  scenario_dev "$results_root/dev"

  echo "[2/4] Local Production..."
  scenario_local_prod "$results_root/lp"

  echo "[3/4] Proxy Deployment..."
  scenario_proxy "$results_root/px"

  echo "[4/4] Cloud Deployment..."
  scenario_cloud "$results_root/cl"

  print_report "$results_root"
}

main "$@"
