#!/usr/bin/env bash
# Smoke-test a production `next build` of one branded surface (ADR-074).
#
#   cd client
#   NEXT_PUBLIC_LATENTLAB_APP=filescape NEXT_PUBLIC_LATENTLAB_SURFACE=web pnpm build
#   scripts/smoke-surface.sh filescape web
#
# Boots the standalone server the way the Dockerfile and the Electron
# launcher do, then asserts the handful of things that distinguish the
# surfaces from one another — the checks a compile alone cannot make:
#
#   * `/` renders that brand's own landing (its display name is in the HTML)
#   * filescape/web is landing-only: every app path bounces back to `/`
#   * every other target opens `/app` (no redirect, no server error)
#
# No backend is needed: the landing and `/app` degrade to empty data when
# the API is unreachable. Exit status is the verdict; CI runs this per
# (app, surface) pair in .github/workflows/build-surfaces.yml.
set -euo pipefail

APP="${1:?usage: smoke-surface.sh <platform|mirror|filescape> <web|electron>}"
SURFACE="${2:?usage: smoke-surface.sh <platform|mirror|filescape> <web|electron>}"
# Port: SMOKE_PORT when set, else a free one picked by the OS. CI runs the
# six (brand, surface) smoke tests in parallel, and on a shared runner host
# (the Lab's four slots live on one machine) a fixed port made two of them
# race for it: `listen EADDRINUSE 127.0.0.1:3123` on main right after a
# merge, with nothing wrong in either build.
if [ -n "${SMOKE_PORT:-}" ]; then
  PORT="$SMOKE_PORT"
else
  PORT="$(node -e '
    const s = require("net").createServer();
    s.listen(0, "127.0.0.1", () => {
      process.stdout.write(String(s.address().port));
      s.close();
    });
  ')"
fi

CLIENT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STANDALONE="$CLIENT_DIR/.next/standalone"

case "$APP" in
  platform)  EXPECT="Latent Lab" ;;
  mirror)    EXPECT="Algorithmic Mirror" ;;
  filescape) EXPECT=">filescape<" ;;   # the rendered wordmark; the bare slug is in every asset path
  *) echo "unknown app: $APP" >&2; exit 2 ;;
esac
case "$SURFACE" in
  web|electron) ;;
  *) echo "unknown surface: $SURFACE" >&2; exit 2 ;;
esac

if [ ! -f "$STANDALONE/server.js" ]; then
  echo "no standalone build at $STANDALONE — run \`pnpm build\` first" >&2
  exit 2
fi

# Standalone output omits public/ and .next/static; make the same copies the
# Dockerfile (and electron-app/scripts/build-client.sh) make.
rm -rf "$STANDALONE/public" "$STANDALONE/.next/static"
cp -R "$CLIENT_DIR/public" "$STANDALONE/public"
mkdir -p "$STANDALONE/.next/cache"
cp -R "$CLIENT_DIR/.next/static" "$STANDALONE/.next/static"

LOG="$(mktemp)"
BODY="$(mktemp)"
PORT="$PORT" HOSTNAME=127.0.0.1 \
  AUTH_SECRET=smoke-test-secret AUTH_TRUST_HOST=true NEXT_TELEMETRY_DISABLED=1 \
  node "$STANDALONE/server.js" >"$LOG" 2>&1 &
SERVER_PID=$!
cleanup() {
  kill "$SERVER_PID" 2>/dev/null || true
  wait "$SERVER_PID" 2>/dev/null || true
  rm -f "$LOG" "$BODY"
}
trap cleanup EXIT

BASE="http://127.0.0.1:$PORT"

# HTTP probe through Node's built-in fetch (Node ≥ 18), not curl: curl is
# not a given on every CI runner (the Media Lab's Debian runners ship none),
# while node is — this script boots the server with it. Prints
# "<status> <absolute redirect URL or empty>" (curl's `%{http_code}
# %{redirect_url}` shape, which the checks below compare against) and
# writes the body to $2 when given; exits non-zero when nothing answers.
probe() {
  node -e '
    const [url, out] = process.argv.slice(1);
    fetch(url, { redirect: "manual" }).then(async (r) => {
      const body = Buffer.from(await r.arrayBuffer());
      if (out) require("fs").writeFileSync(out, body);
      const loc = r.headers.get("location");
      process.stdout.write(`${r.status} ${loc ? new URL(loc, url).href : ""}`);
    }).catch(() => process.exit(7));
  ' "$1" "${2:-}"
}

fail() {
  echo "SMOKE FAIL [$APP/$SURFACE]: $*" >&2
  echo "--- server log ---" >&2
  cat "$LOG" >&2
  exit 1
}

# Wait for the server to answer at all (any status).
up=0
for _ in $(seq 1 60); do
  if probe "$BASE/" >/dev/null 2>&1; then up=1; break; fi
  kill -0 "$SERVER_PID" 2>/dev/null || fail "server exited before answering"
  sleep 1
done
[ "$up" = 1 ] || fail "server did not answer on $BASE within 60s"

# 1. The landing carries the brand.
code=$(probe "$BASE/" "$BODY" | cut -d' ' -f1)
[ "$code" = 200 ] || fail "GET / returned $code"
grep -q "$EXPECT" "$BODY" || fail "GET / does not mention \"$EXPECT\""
echo "ok  [$APP/$SURFACE] / renders the $APP landing (found $EXPECT)"

# 2. App reachability follows the surface.
if [ "$APP" = filescape ] && [ "$SURFACE" = web ]; then
  for path in /app /upload; do
    out=$(probe "$BASE$path")
    case "$out" in
      30[1278]\ */) echo "ok  [$APP/$SURFACE] $path -> / (landing-only surface)" ;;
      *) fail "$path should redirect to / on filescape/web, got: $out" ;;
    esac
  done
else
  out=$(probe "$BASE/app")
  [ "$out" = "200 " ] || fail "GET /app should open the app on $APP/$SURFACE, got: $out"
  echo "ok  [$APP/$SURFACE] /app opens"
fi

echo "SMOKE PASS [$APP/$SURFACE]"
