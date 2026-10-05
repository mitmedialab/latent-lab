#!/usr/bin/env bash
# Build + push + deploy the GPU OCR parser to Cloud Run.
#
# Strict opt-in path: this does NOT modify the CPU parser image, the
# in-cluster docker-compose `ocr-parser` service, or electron's native
# parser. It builds ocr_parser_service/Dockerfile.gpu and deploys it as a
# *separate* Cloud Run service. The cluster keeps running its own parser
# until you flip OCR_PARSER_URL on the processing-server.
#
# Prereqs (one-time per project):
#   1. gcloud auth login && gcloud config set project ${PROJECT_ID}
#   2. L4 GPU quota in ${REGION} (request via the Cloud Console; the metric
#      is run.googleapis.com/nvidia_l4_gpu_allocation_no_zonal_redundancy).
#   3. Re-run with `enable-apis` once to flip on run / cloudbuild /
#      artifactregistry APIs.
#
# Usage:
#   ./scripts/deploy-cloudrun-parser.sh                # all (enable+build+deploy)
#   ./scripts/deploy-cloudrun-parser.sh enable-apis    # enable APIs only
#   ./scripts/deploy-cloudrun-parser.sh build          # build + push only
#   ./scripts/deploy-cloudrun-parser.sh deploy         # deploy + IAM grant only
#
# Override defaults via env: PROJECT_ID, REGION, REPO, SERVICE, INVOKER_SA,
# MIN_INSTANCES, MAX_INSTANCES.

set -euo pipefail

PROJECT_ID="${PROJECT_ID:-your-gcp-project}"
REGION="${REGION:-us-central1}"
REPO="${REPO:-cloud-run-source-deploy}"
SERVICE="${SERVICE:-ocr-parser-gpu}"
INVOKER_SA="${INVOKER_SA:-your-invoker-sa@your-gcp-project.iam.gserviceaccount.com}"
# min=0 means scale to zero when idle (no GPU cost at rest, ~30-60s cold
# start on the first call after idling). Bump to 1 for the duration of a
# large ingest so the GPU stays warm and the layout/EasyOCR models stay
# in-process. Flip back to 0 (or delete the service) when done.
MIN_INSTANCES="${MIN_INSTANCES:-0}"
MAX_INSTANCES="${MAX_INSTANCES:-1}"

IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/${SERVICE}:latest"
PARSER_DIR="$(cd "$(dirname "$0")/../ocr_parser_service" && pwd)"

log() { printf '\n\033[1;36m>>>\033[0m %s\n' "$*"; }

enable_apis() {
  log "Enabling required APIs on ${PROJECT_ID}..."
  gcloud services enable \
    run.googleapis.com \
    cloudbuild.googleapis.com \
    artifactregistry.googleapis.com \
    --project="${PROJECT_ID}"
}

build_and_push() {
  log "Building ${IMAGE} via Cloud Build (using Dockerfile.gpu)..."
  gcloud builds submit "${PARSER_DIR}" \
    --project="${PROJECT_ID}" \
    --config="${PARSER_DIR}/cloudbuild.gpu.yaml" \
    --substitutions="_IMAGE=${IMAGE}"
}

deploy() {
  log "Deploying ${SERVICE} to Cloud Run in ${REGION}..."
  # Flags worth knowing about:
  #   --no-allow-unauthenticated  : Cloud Run IAM gates access. Callers must
  #                                 present an OIDC token with audience =
  #                                 service URL and have roles/run.invoker.
  #   --gpu=1 --gpu-type=nvidia-l4: the only Cloud Run GPU SKU today.
  #   --no-gpu-zonal-redundancy   : required for the per-region L4 quota
  #                                 we requested (no_zonal_redundancy).
  #   --no-cpu-throttling         : GPU instances must keep CPU on; pricing
  #                                 reflects this (full lifecycle, not per-req).
  #   --concurrency=1             : one parse batch per instance at a time.
  #                                 docling + EasyOCR already saturate the GPU.
  #   --timeout=3600              : max Cloud Run request timeout. Per-file
  #                                 on L4 should be seconds; this is a ceiling.
  #   --execution-environment=gen2: required for GPU; explicit for clarity.
  # Env vars mirror docker-compose.cloud.yaml's ocr-parser block — same
  # behavior on this image as in-cluster, just GPU-accelerated.
  gcloud run deploy "${SERVICE}" \
    --project="${PROJECT_ID}" \
    --region="${REGION}" \
    --image="${IMAGE}" \
    --gpu=1 \
    --gpu-type=nvidia-l4 \
    --no-gpu-zonal-redundancy \
    --cpu=8 \
    --memory=32Gi \
    --concurrency=1 \
    --timeout=3600 \
    --min-instances="${MIN_INSTANCES}" \
    --max-instances="${MAX_INSTANCES}" \
    --no-cpu-throttling \
    --no-allow-unauthenticated \
    --port=8085 \
    --execution-environment=gen2 \
    --set-env-vars="PARSER_EMBEDS=false,PDF_BATCH_WORKERS=1,PARSER_FILE_TIMEOUT=1200,OCR_ACCELERATOR_DEVICE=auto,IMAGE_CAPTIONING=false,HF_HOME=/tmp/hf,EASYOCR_MODULE_PATH=/tmp/easyocr"

  log "Granting roles/run.invoker on ${SERVICE} to ${INVOKER_SA}..."
  gcloud run services add-iam-policy-binding "${SERVICE}" \
    --project="${PROJECT_ID}" \
    --region="${REGION}" \
    --member="serviceAccount:${INVOKER_SA}" \
    --role="roles/run.invoker"

  URL="$(gcloud run services describe "${SERVICE}" \
        --project="${PROJECT_ID}" --region="${REGION}" \
        --format='value(status.url)')"
  log "Done. Service URL:"
  echo "      ${URL}"
  cat <<EOF

To point your deployment at this GPU parser, add to .env (next to the existing
OCR_PARSER_URL entry — or replace it):

    OCR_PARSER_URL=${URL}
    OCR_PARSER_AUTH=oidc

Then on your deployment:

    docker compose -f docker-compose.cloud.yaml stop ocr-parser
    docker compose -f docker-compose.cloud.yaml up -d processing-server

To revert: remove the two env lines, then:

    docker compose -f docker-compose.cloud.yaml up -d ocr-parser processing-server

To stop paying for an idle GPU when you're done:

    gcloud run services update ${SERVICE} \\
        --region=${REGION} --min-instances=0    # if MIN_INSTANCES was bumped
    # or fully remove:
    gcloud run services delete ${SERVICE} --region=${REGION}

EOF
}

case "${1:-all}" in
  enable-apis) enable_apis ;;
  build)       build_and_push ;;
  deploy)      deploy ;;
  all)         enable_apis; build_and_push; deploy ;;
  *)           echo "Usage: $0 [enable-apis|build|deploy|all]"; exit 1 ;;
esac
