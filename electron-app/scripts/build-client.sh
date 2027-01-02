#!/bin/bash
# ============================================
# Pre-build script: Build Next.js client for Electron packaging
# ============================================
# Builds the Next.js client in standalone mode and copies the output
# to client-standalone/ at the repo root for bundling into the .app.
#
# Run automatically via `npm run prebuild:mac` or manually.
# ============================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CLIENT_DIR="$REPO_ROOT/client"
OUTPUT_DIR="$REPO_ROOT/client-standalone"

echo "Building Next.js client for Electron packaging..."
echo "  Client dir: $CLIENT_DIR"
echo "  Output dir: $OUTPUT_DIR"

# Build environment — these are baked into the Next.js build
export NEXT_PUBLIC_API_URL="http://localhost:8000"
export NEXT_PUBLIC_WEBSOCKET_URL="ws://localhost:8765"
export NEXTAUTH_URL="http://localhost:3000"
# Match the bundled processing server (env.electron.template OCR_PARSING=true)
# so the folder-upload extension allowlist accepts the full set the backend
# can process. Without this the packaged app silently restricts uploads to
# {.pdf,.txt}.
export NEXT_PUBLIC_OCR_PARSING="true"
# Branded app this DMG is (ADR-074): platform (Latent Lab) or filescape.
# Baked into the client bundle; the Python services read LATENTLAB_APP from
# the runtime .env, so a filescape build sets both to "filescape".
export NEXT_PUBLIC_LATENTLAB_APP="${LATENTLAB_APP:-platform}"
# This bundle only ever runs inside the DMG.
export NEXT_PUBLIC_LATENTLAB_SURFACE="electron"
echo "  Brand: $NEXT_PUBLIC_LATENTLAB_APP (surface: electron)"

cd "$CLIENT_DIR"

# Install dependencies if needed
if [ ! -d "node_modules" ]; then
  echo "Installing client dependencies..."
  pnpm install
fi

# Build the Next.js app (output: standalone mode per next.config.js)
echo "Running Next.js build..."
pnpm build

# Copy standalone output to the expected location
echo "Copying standalone build to $OUTPUT_DIR..."
rm -rf "$OUTPUT_DIR"
cp -R ".next/standalone/" "$OUTPUT_DIR/"

# Copy static assets (not included in standalone by default). `src/.` copies
# the directory's CONTENTS on BSD and GNU cp alike; a trailing slash alone
# does so only on macOS, and GNU cp nested a second `static/` (every chunk
# then 404s) when the script was run on Linux.
if [ -d ".next/static" ]; then
  mkdir -p "$OUTPUT_DIR/.next/static"
  cp -R ".next/static/." "$OUTPUT_DIR/.next/static/"
fi

# Copy public assets
if [ -d "public" ]; then
  cp -R "public" "$OUTPUT_DIR/public"
fi

echo "Client build complete: $OUTPUT_DIR"
