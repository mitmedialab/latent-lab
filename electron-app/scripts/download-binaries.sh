#!/bin/bash
# ============================================
# Download the object store, Ollama, uv and PostgreSQL for Electron packaging
# ============================================
# Downloads platform-specific binaries into electron-app/bin/ for bundling
# into the macOS .app package.
#
# Usage:
#   ./download-binaries.sh               # Download all binaries
#   ./download-binaries.sh object-store  # Download Versity Gateway only
#   ./download-binaries.sh uv       # Download uv only
#   ./download-binaries.sh pgsql    # Download PostgreSQL only
# ============================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$SCRIPT_DIR/../bin"

ARCH=$(uname -m)
if [ "$ARCH" = "arm64" ]; then
  VGW_ARCH="Darwin_arm64"
else
  VGW_ARCH="Darwin_x86_64"
fi

mkdir -p "$BIN_DIR"

# Every download is verified against a checksum before it is extracted or
# installed: the archives below become code that ships inside the signed
# app, and a pin by version alone trusts whatever the download host serves.
#   verify_sha256 <file> <expected-hex> <label>
verify_sha256() {
  local file="$1" expected="$2" label="$3"
  if ! [[ "$expected" =~ ^[0-9a-f]{64}$ ]]; then
    echo "ERROR: no usable sha256 for ${label} (got '${expected}')" >&2
    return 1
  fi
  echo "${expected}  ${file}" | shasum -a 256 -c - >/dev/null || {
    echo "ERROR: checksum mismatch for ${label}: expected ${expected}, got $(shasum -a 256 "$file" | cut -d' ' -f1)" >&2
    return 1
  }
  echo "  verified sha256 ${expected} (${label})"
}

download_object_store() {
  # Versity Gateway (Apache-2.0): the S3-compatible object store the app
  # bundles. One static binary; objects are plain files under the data dir.
  # Pinned by version and by the sha256 from the release's checksums.txt.
  local VGW_VERSION="${VGW_VERSION:-v1.8.0}"
  local sha256
  case "$VGW_ARCH" in
    Darwin_arm64)  sha256="4953096f65a9c0d62ab184fb6b2ba7c2435229205cf00a56cb62cd4bf6b216ca" ;;
    Darwin_x86_64) sha256="104bd978e80ef0173554cfd8630ccc5bac24b00da440510b60365a3b6b6ab134" ;;
  esac
  local work
  work="$(mktemp -d)"
  local tgz="$work/versitygw_${VGW_VERSION}_${VGW_ARCH}.tar.gz"
  local url="https://github.com/versity/versitygw/releases/download/${VGW_VERSION}/versitygw_${VGW_VERSION}_${VGW_ARCH}.tar.gz"

  echo "Downloading Versity Gateway ${VGW_VERSION} for ${VGW_ARCH}..."
  curl -fSL "$url" -o "$tgz"
  verify_sha256 "$tgz" "$sha256" "versitygw ${VGW_VERSION} ${VGW_ARCH}" || { rm -rf "$work"; exit 1; }
  local extract="$work/extract"
  mkdir -p "$extract"
  tar -xzf "$tgz" -C "$extract"
  # The tarball unpacks to versitygw_<version>_<arch>/{versitygw,LICENSE,NOTICE,README.md}.
  mv "$extract"/versitygw_*/versitygw "$BIN_DIR/versitygw"
  mv "$extract"/versitygw_*/LICENSE "$BIN_DIR/versitygw.LICENSE"
  mv "$extract"/versitygw_*/NOTICE "$BIN_DIR/versitygw.NOTICE"
  rm -rf "$work"
  chmod +x "$BIN_DIR/versitygw"
  echo "  -> $BIN_DIR/versitygw ($("$BIN_DIR/versitygw" --version 2>/dev/null | head -1))"
}

download_ollama() {
  # Ollama distributes a tgz archive containing the CLI binary + shared libs
  # (Metal, MLX, ggml). We extract everything into bin/ollama-dist/ and keep
  # the main binary at bin/ollama for easy discovery. Verified against the
  # release's own sha256sum.txt (one line per asset, "<sha>  ./<name>").
  local OLLAMA_VERSION="${OLLAMA_VERSION:-v0.18.2}"
  local OLLAMA_RELEASE="https://github.com/ollama/ollama/releases/download/${OLLAMA_VERSION}"
  local OLLAMA_URL="${OLLAMA_RELEASE}/ollama-darwin.tgz"
  local OLLAMA_DIR="$BIN_DIR/ollama-dist"
  local work
  work="$(mktemp -d)"

  echo "Downloading Ollama ${OLLAMA_VERSION} for macOS..."
  curl -fSL "$OLLAMA_URL" -o "$work/ollama-darwin.tgz"
  curl -fSL "${OLLAMA_RELEASE}/sha256sum.txt" -o "$work/sha256sum.txt"
  local expected
  expected=$(grep -E '(^|[ /])ollama-darwin\.tgz$' "$work/sha256sum.txt" | head -1 | awk '{print $1}')
  verify_sha256 "$work/ollama-darwin.tgz" "$expected" "ollama ${OLLAMA_VERSION} ollama-darwin.tgz" || { rm -rf "$work"; exit 1; }

  echo "Extracting Ollama..."
  rm -rf "$OLLAMA_DIR"
  mkdir -p "$OLLAMA_DIR"
  # A tar error is a broken archive, never something to continue past.
  tar -xzf "$work/ollama-darwin.tgz" -C "$OLLAMA_DIR"
  rm -rf "$work"

  chmod +x "$OLLAMA_DIR/ollama"

  echo "  -> $OLLAMA_DIR/ (binary + shared libs)"
  ls -lh "$OLLAMA_DIR/" | head -20
}

download_uv() {
  # uv is a single static binary — download the correct arch variant.
  # Verified against the release's per-asset "<archive>.sha256" file
  # (sha256sum format: "<sha>  <name>").
  local UV_VERSION="${UV_VERSION:-0.7.12}"
  if [ "$ARCH" = "arm64" ]; then
    UV_ARCH="aarch64-apple-darwin"
  else
    UV_ARCH="x86_64-apple-darwin"
  fi
  local UV_URL="https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-${UV_ARCH}.tar.gz"
  local work
  work="$(mktemp -d)"

  echo "Downloading uv ${UV_VERSION} for ${UV_ARCH}..."
  curl -fSL "$UV_URL" -o "$work/uv-${UV_ARCH}.tar.gz"
  curl -fSL "${UV_URL}.sha256" -o "$work/uv-${UV_ARCH}.tar.gz.sha256"
  local expected
  expected=$(awk '{print $1}' "$work/uv-${UV_ARCH}.tar.gz.sha256" | head -1)
  verify_sha256 "$work/uv-${UV_ARCH}.tar.gz" "$expected" "uv ${UV_VERSION} ${UV_ARCH}" || { rm -rf "$work"; exit 1; }

  echo "Extracting uv..."
  tar -xzf "$work/uv-${UV_ARCH}.tar.gz" -C "$work"
  mv "$work/uv-${UV_ARCH}/uv" "$BIN_DIR/uv"
  rm -rf "$work"

  chmod +x "$BIN_DIR/uv"
  echo "  -> $BIN_DIR/uv"
}

# Start the assembled bundle ONCE, from bin/pgsql, and prove what the
# relocation promises (native/pg-relocation.js, ADR-083): initdb finds its
# share directory by itself (no -L), the server's pg_config() reports
# SHAREDIR and PKGLIBDIR inside the bundle, and CREATE EXTENSION vector loads
# the bundled module through $libdir. It runs on a unix socket in a scratch
# directory (no TCP port) with the C locale, as the app does, and makes "a
# fresh DMG build starts PostgreSQL with pgvector" a build-time fact.
# PGSQL_BUNDLE_SELFTEST=0 skips it; PostgreSQL will not run as root, so a
# root build skips it with a warning.
selftest_pgsql_bundle() {
  local pgsql_dir="$1" pg_version="$2"
  if [ "${PGSQL_BUNDLE_SELFTEST:-1}" = "0" ]; then
    echo "Skipping the PostgreSQL bundle self-test (PGSQL_BUNDLE_SELFTEST=0)"
    return 0
  fi
  if [ "$(id -u)" = "0" ]; then
    echo "WARNING: running as root; PostgreSQL will not start as root, skipping the bundle self-test" >&2
    return 0
  fi
  echo "Self-test: starting the bundled PostgreSQL once (relocation + pgvector)..."
  local scratch data log
  local port=54329   # no TCP listener; the socket file is named after it
  scratch="$(mktemp -d)"
  data="$scratch/data"
  log="$scratch/postgres.log"
  local pg_ctl="$pgsql_dir/bin/pg_ctl" psql="$pgsql_dir/bin/psql"

  selftest_fail() {
    echo "ERROR: PostgreSQL bundle self-test failed: $1" >&2
    if [ -f "$log" ]; then echo "--- $log (tail) ---" >&2; tail -n 40 "$log" >&2; fi
    LC_ALL=C "$pg_ctl" stop -D "$data" -m immediate >/dev/null 2>&1 || true
    rm -rf "$scratch"
    exit 1
  }

  LC_ALL=C LANG=C "$pgsql_dir/bin/initdb" -D "$data" --auth=trust --username=latentlab \
      --encoding=UTF8 --locale=C >"$scratch/initdb.log" 2>&1 \
    || selftest_fail "initdb exited $? (it reads postgres.bki from the relocated share directory and loads \$libdir/plpgsql): $(tail -n 20 "$scratch/initdb.log")"

  LC_ALL=C LANG=C "$pg_ctl" -w -t 60 start -D "$data" -l "$log" \
      -o "-p $port -c listen_addresses='' -c unix_socket_directories='$scratch' -c lc_messages=C -c lc_monetary=C -c lc_numeric=C -c lc_time=C" \
      >"$scratch/pg_ctl.log" 2>&1 \
    || selftest_fail "pg_ctl start exited $?: $(tail -n 20 "$scratch/pg_ctl.log")"

  local sql="SELECT name || '=' || setting FROM pg_catalog.pg_config() WHERE name IN ('SHAREDIR', 'PKGLIBDIR') ORDER BY name"
  local resolved expected real_dir
  resolved="$(LC_ALL=C "$psql" -X -h "$scratch" -p "$port" -U latentlab -d postgres -tAc "$sql" 2>&1)" \
    || selftest_fail "pg_config() query failed: $resolved"
  real_dir="$(cd "$pgsql_dir" && pwd -P)"
  expected="PKGLIBDIR=$real_dir/lib/postgresql
SHAREDIR=$real_dir/share/postgresql@${pg_version}"
  if [ "$resolved" != "$expected" ]; then
    selftest_fail "the server resolves its directories outside the bundle:
$resolved
expected:
$expected"
  fi

  local vector_out
  vector_out="$(LC_ALL=C "$psql" -X -h "$scratch" -p "$port" -U latentlab -d postgres -v ON_ERROR_STOP=1 -tA \
      -c "CREATE EXTENSION vector" -c "SELECT '[1,2,3]'::vector <-> '[1,2,4]'::vector" 2>&1)" \
    || selftest_fail "CREATE EXTENSION vector failed: $vector_out"

  LC_ALL=C "$pg_ctl" stop -D "$data" -m fast >/dev/null 2>&1 || true
  rm -rf "$scratch"
  unset -f selftest_fail
  echo "  self-test passed: SHAREDIR and PKGLIBDIR resolve inside the bundle; CREATE EXTENSION vector works"
}

download_pgsql() {
  # Downloads PostgreSQL 16 and all shared-library dependencies from Homebrew
  # bottles, extracts only the needed files, rewrites dylib paths to be
  # relocatable using @loader_path, and rewrites the directories compiled
  # into the programs so PostgreSQL resolves share/ and lib/postgresql/
  # inside the bundle (native/pg-relocation.js, ADR-083): the bundle works
  # from any path on any Mac and touches nothing outside itself.
  local PG_VERSION="16"
  local PGSQL_DIR="$BIN_DIR/pgsql"
  local TMP_BREW
  TMP_BREW="$(mktemp -d)"

  # macOS version tag for Homebrew bottles
  if [ "$ARCH" = "arm64" ]; then
    BOTTLE_TAG="arm64_sequoia"
  else
    BOTTLE_TAG="sequoia"
  fi

  echo "Downloading PostgreSQL ${PG_VERSION} and dependencies from Homebrew..."
  rm -rf "$PGSQL_DIR"
  mkdir -p "$PGSQL_DIR"/{bin,lib,share}

  # Helper: download a Homebrew bottle via GHCR (anonymous auth)
  fetch_bottle() {
    local formula="$1"   # e.g. "postgresql@16", "openssl@3", "gettext"
    local ghcr_path="$2" # e.g. "homebrew/core/postgresql/16"
    local sha256="$3"

    echo "  Fetching $formula..."
    local TOKEN
    TOKEN=$(curl -s "https://ghcr.io/token?service=ghcr.io&scope=repository:${ghcr_path}:pull" \
      | python3 -c "import sys,json; print(json.load(sys.stdin)['token'])")
    curl -fSL -H "Authorization: Bearer $TOKEN" \
      "https://ghcr.io/v2/${ghcr_path}/blobs/sha256:${sha256}" \
      -o "$TMP_BREW/${formula}.tar.gz"
    # The blob is addressed by its digest; check the bytes match it.
    verify_sha256 "$TMP_BREW/${formula}.tar.gz" "$sha256" "Homebrew bottle ${formula}" || exit 1
  }

  # Fetch all bottles (versions pinned to known-good arm64_sequoia bottles)
  fetch_bottle "postgresql@16" "homebrew/core/postgresql/16" \
    "ac56f3f97c6caa0dda4497b896f3442e4a007cd29a2d9cb8004704b2afbb4b12"
  fetch_bottle "openssl@3" "homebrew/core/openssl/3" \
    "ec5f544dd01f678d7bd9f5f2aa3f7ae5b8b7859d3e08158e52e02b383c14ef35"
  fetch_bottle "icu4c@78" "homebrew/core/icu4c/78" \
    "d1206febbce23e5014f51b631afd7129b2a247ee18a9f97226cd5889e66c1686"
  fetch_bottle "gettext" "homebrew/core/gettext" \
    "982f3a3cc24df4f552efc1b6ed6303d2920b2d5b1c1975fe3d9bd7418b8fa532"
  fetch_bottle "krb5" "homebrew/core/krb5" \
    "a9db2ba99f3e99279c4aac0277cdba955510d27f09bde6051b100e660c1a1c28"
  fetch_bottle "lz4" "homebrew/core/lz4" \
    "5bd143b7b784989e549637ea4e484af85ba481e640dde69bc35f3843ae25abc6"
  fetch_bottle "zstd" "homebrew/core/zstd" \
    "d72adf48460a8384b256f88061cd7b9df4977df7fa2e0794051d427db754a565"
  fetch_bottle "readline" "homebrew/core/readline" \
    "2e055f7b620fcbe1f809e850a23a68daa429edcf9b484b1967f9a49d89ebed8e"

  echo "Extracting bottles..."
  for f in "$TMP_BREW"/*.tar.gz; do
    tar -xzf "$f" -C "$TMP_BREW"
  done

  # Copy PostgreSQL binaries, libs, and share
  echo "Assembling PostgreSQL bundle..."
  local PG_EXTRACT="$TMP_BREW/postgresql@16"
  local PG_VER_DIR
  PG_VER_DIR=$(ls -d "$PG_EXTRACT"/*/ | head -1)  # e.g. .../16.13/

  # ── pgvector ───────────────────────────────────────────────────────────
  # The v2 engine (ADR-068) needs the `vector` extension: the p1 migration
  # runs CREATE EXTENSION vector, and without it first-run setup fails
  # (manage_db.py exits 1 → setup.js aborts). The Homebrew pgvector bottle
  # is compiled against a different PostgreSQL major, so PG 16's module
  # magic check would reject it — instead we build pgvector from a pinned
  # source release against the PG 16 keg we just extracted. Staging the
  # result INTO the keg means the assembly, @loader_path relocation and
  # codesign passes below carry it along with the rest of lib/postgresql.
  build_pgvector_into_keg() {
    local keg="$1" version="$2" expected_sha="$3"
    local src_tgz="$TMP_BREW/pgvector-${version}.tar.gz"
    local src_dir="$TMP_BREW/pgvector-${version}"
    local server_inc="$keg/include/postgresql/server"
    local pgxs_mk="$keg/lib/postgresql/pgxs/src/makefiles/pgxs.mk"

    echo "Building pgvector ${version} against bundled PostgreSQL ${PG_VERSION}..."
    if [ ! -f "$server_inc/postgres.h" ]; then
      echo "ERROR: $server_inc/postgres.h not found — the postgresql@${PG_VERSION} bottle has no server headers; cannot build pgvector" >&2
      exit 1
    fi
    if [ ! -f "$pgxs_mk" ]; then
      echo "ERROR: $pgxs_mk not found — the postgresql@${PG_VERSION} bottle has no PGXS; cannot build pgvector" >&2
      exit 1
    fi

    curl -fSL "https://github.com/pgvector/pgvector/archive/refs/tags/v${version}.tar.gz" -o "$src_tgz"
    # Always printed so a CI log yields the value to pin below.
    echo "  pgvector ${version} tarball sha256: $(shasum -a 256 "$src_tgz" | cut -d' ' -f1)"
    if [ -n "$expected_sha" ]; then
      echo "${expected_sha}  ${src_tgz}" | shasum -a 256 -c - >/dev/null \
        || { echo "ERROR: pgvector ${version} tarball checksum mismatch" >&2; exit 1; }
    else
      echo "  WARNING: PGVECTOR_SHA256 is not pinned; tarball was not verified" >&2
    fi
    rm -rf "$src_dir"
    tar -xzf "$src_tgz" -C "$TMP_BREW"

    # PGXS only asks pg_config for install directories (and --pgxs), so
    # answer those from the extracted keg in plain shell rather than running
    # the bottle's own pg_config. Before the relocation pass below that
    # binary still references its dylibs at Homebrew paths, and on a machine
    # without Homebrew's gettext it dies with "Symbol not found:
    # _libintl_bindtextdomain" (the CI DMG job did exactly that). It would
    # also print the paths Homebrew *would* install to, not the keg on disk.
    local shim="$TMP_BREW/pg_config"
    cat > "$shim" <<EOF
#!/bin/bash
keg="$keg"
for arg in "\$@"; do
  case "\$arg" in
    --bindir)              echo "\$keg/bin" ;;
    --sharedir)            echo "\$keg/share/postgresql@${PG_VERSION}" ;;
    --sysconfdir)          echo "\$keg/etc/postgresql@${PG_VERSION}" ;;
    --includedir)          echo "\$keg/include/postgresql" ;;
    --pkgincludedir)       echo "\$keg/include/postgresql" ;;
    --includedir-server)   echo "\$keg/include/postgresql/server" ;;
    --includedir-internal) echo "\$keg/include/postgresql/internal" ;;
    --libdir)              echo "\$keg/lib" ;;
    --pkglibdir)           echo "\$keg/lib/postgresql" ;;
    --localedir)           echo "\$keg/share/locale" ;;
    --mandir)              echo "\$keg/share/man" ;;
    --docdir|--htmldir)    echo "\$keg/share/doc/postgresql@${PG_VERSION}" ;;
    --pgxs)                echo "$pgxs_mk" ;;
    --version)             echo "PostgreSQL ${PG_VERSION}" ;;
    *)                     echo "" ;;
  esac
done
EOF
    chmod +x "$shim"

    # PGXS's Makefile.global also carries configure-time literals (include
    # dirs, and the SDK sysroot the bottle was built against). Command-line
    # variables override makefile assignments, so pass the ones that matter
    # for a build — and point the sysroot at THIS machine's SDK, since the
    # bottle's baked-in Xcode path rarely exists on the build Mac.
    #
    # The bottle's CPPFLAGS name its dependencies' headers at unrelocated
    # @@HOMEBREW_PREFIX@@/opt/<formula>/include paths, and PostgreSQL was
    # built --enable-nls, so its c.h includes <libintl.h> — without gettext's
    # headers every object fails with "'libintl.h' file not found". The
    # same bottles are already extracted beside the keg; hand their include
    # dirs to PGXS through PG_CPPFLAGS (prepended to CPPFLAGS by pgxs.mk).
    local dep_cppflags="" dep_inc gettext_inc=""
    for formula in gettext openssl@3 icu4c@78 krb5 lz4 zstd readline; do
      dep_inc=$(ls -d "$TMP_BREW/$formula"/*/include 2>/dev/null | head -1)
      if [ -n "$dep_inc" ]; then
        dep_cppflags="$dep_cppflags -I$dep_inc"
        [ "$formula" = gettext ] && gettext_inc="$dep_inc"
      fi
    done
    if [ ! -f "$gettext_inc/libintl.h" ]; then
      echo "ERROR: the gettext bottle has no include/libintl.h; pgvector cannot compile against an NLS-enabled PostgreSQL" >&2
      exit 1
    fi
    local -a make_vars=(
      "PG_CONFIG=$shim"
      "PG_CPPFLAGS=$dep_cppflags"
      "includedir_server=$server_inc"
      "includedir_internal=$keg/include/postgresql/internal"
      "pkglibdir=$keg/lib/postgresql"
    )
    local sdk
    sdk=$(xcrun --show-sdk-path 2>/dev/null || true)
    if [ -n "$sdk" ]; then
      make_vars+=("PG_SYSROOT=$sdk")
    fi
    make -C "$src_dir" "${make_vars[@]}" -j"$(sysctl -n hw.ncpu 2>/dev/null || echo 4)"

    local module=""
    for cand in "$src_dir/vector.dylib" "$src_dir/vector.so"; do
      if [ -f "$cand" ]; then module="$cand"; break; fi
    done
    if [ -z "$module" ]; then
      echo "ERROR: pgvector build produced no vector module in $src_dir" >&2
      exit 1
    fi

    local ext_dir="$keg/share/postgresql@${PG_VERSION}/extension"
    mkdir -p "$keg/lib/postgresql" "$ext_dir"
    cp "$module" "$keg/lib/postgresql/"
    cp "$src_dir/vector.control" "$ext_dir/"
    cp "$src_dir"/sql/vector--*.sql "$ext_dir/"
    echo "  pgvector ${version}: $(basename "$module") + $(ls "$ext_dir"/vector--*.sql | wc -l | tr -d ' ') SQL files staged into the keg"
  }

  local PGVECTOR_VERSION="0.8.6"
  # sha256 of https://github.com/pgvector/pgvector/archive/refs/tags/v0.8.6.tar.gz
  # (value printed by two independent CI runners; the build prints the
  # checksum of whatever it downloaded so a mismatch is easy to diagnose).
  # Empty = download is not verified (a warning is printed).
  local PGVECTOR_SHA256="10bf9938906e5d643bbc4a7eea104b6f57ba4898e5b76b20e60484ea1d5a7f8f"
  build_pgvector_into_keg "$PG_VER_DIR" "$PGVECTOR_VERSION" "$PGVECTOR_SHA256"

  # Binaries we need
  for bin in pg_ctl initdb postgres psql createdb pg_isready; do
    cp "$PG_VER_DIR/bin/$bin" "$PGSQL_DIR/bin/"
  done

  # PG's own libs + extensions ($libdir points to lib/postgresql/)
  cp "$PG_VER_DIR"/lib/*.dylib "$PGSQL_DIR/lib/" 2>/dev/null || true
  if [ -d "$PG_VER_DIR/lib/postgresql" ]; then
    cp -R "$PG_VER_DIR/lib/postgresql" "$PGSQL_DIR/lib/"
  fi
  # PG's share (timezone data, etc. — required by initdb)
  cp -R "$PG_VER_DIR/share" "$PGSQL_DIR/"

  # Copy dependency dylibs
  copy_lib() {
    local formula_dir="$1"
    local pattern="$2"
    local src_dir
    src_dir=$(ls -d "$TMP_BREW/$formula_dir"/*/ 2>/dev/null | head -1)
    if [ -n "$src_dir" ]; then
      cp "$src_dir"/lib/$pattern "$PGSQL_DIR/lib/" 2>/dev/null || true
    fi
  }

  copy_lib "openssl@3"  "libssl.3.dylib"
  copy_lib "openssl@3"  "libcrypto.3.dylib"
  copy_lib "icu4c@78"   "libicui18n.78.dylib"
  copy_lib "icu4c@78"   "libicuuc.78.dylib"
  copy_lib "icu4c@78"   "libicudata.78.dylib"
  copy_lib "gettext"    "libintl.8.dylib"
  copy_lib "krb5"       "libgssapi_krb5.*.dylib"
  copy_lib "krb5"       "libkrb5.*.dylib"
  copy_lib "krb5"       "libk5crypto.*.dylib"
  copy_lib "krb5"       "libkrb5support.*.dylib"
  copy_lib "krb5"       "libcom_err.*.dylib"
  copy_lib "lz4"        "liblz4.1.dylib"
  copy_lib "zstd"       "libzstd.1.dylib"
  copy_lib "readline"   "libreadline.8.dylib"

  chmod +x "$PGSQL_DIR"/bin/*

  # Rewrite dylib paths to be relocatable using @loader_path
  echo "Fixing dylib paths for relocatability..."
  # For binaries in bin/: libs are at ../lib/
  # For dylibs in lib/: other libs are in same dir ./
  rewrite_paths() {
    local file="$1"
    local loader_prefix="$2"  # e.g. "@loader_path/../lib" or "@loader_path"

    # Get all @@HOMEBREW_PREFIX@@ and @@HOMEBREW_CELLAR@@ references
    local deps
    deps=$(otool -L "$file" 2>/dev/null | grep "@@HOMEBREW" | awk '{print $1}')
    for dep in $deps; do
      local libname
      libname=$(basename "$dep")
      install_name_tool -change "$dep" "${loader_prefix}/${libname}" "$file" 2>/dev/null || true
    done

    # Also fix the install name for dylibs (the ID)
    local current_id
    current_id=$(otool -D "$file" 2>/dev/null | tail -1)
    if echo "$current_id" | grep -q "@@HOMEBREW"; then
      local libname
      libname=$(basename "$current_id")
      install_name_tool -id "@loader_path/${libname}" "$file" 2>/dev/null || true
    fi
  }

  for bin in "$PGSQL_DIR"/bin/*; do
    rewrite_paths "$bin" "@loader_path/../lib"
  done
  for lib in "$PGSQL_DIR"/lib/*.dylib; do
    rewrite_paths "$lib" "@loader_path"
  done
  # Also fix extension dylibs in lib/postgresql/ — they reference ../lib for shared libs
  for ext in "$PGSQL_DIR"/lib/postgresql/*.dylib; do
    rewrite_paths "$ext" "@loader_path/.."
  done

  # Relocate the compiled-in directories (native/pg-relocation.js, ADR-083).
  # The bottle's programs carry Homebrew's PGBINDIR / PGSHAREDIR / PKGLIBDIR /
  # LOCALEDIR as literal strings, and PostgreSQL resolves share and lib
  # relative to the running binary only when they share a prefix with
  # PGBINDIR (make_relative_path) — which Homebrew's Cellar-vs-opt layout
  # defeats. The patch rewrites all four to one synthetic prefix
  # (/latentlab-pgsql/...), NUL-padded in place, so the server resolves
  # <bundle>/pgsql/share/postgresql@16 and <bundle>/pgsql/lib/postgresql by
  # itself: no symlink anywhere (an earlier build pointed the programs at
  # links in the world-writable temporary directory, which any local user
  # could plant first), and nothing outside the bundle. The Cellar version
  # is read off the extracted bottle because PGBINDIR embeds it; the patcher
  # refuses a bottle whose strings it does not find and verifies the result.
  echo "Relocating compiled-in directories in binaries..."
  chmod +w "$PGSQL_DIR"/bin/*
  local PG_CELLAR_VERSION
  PG_CELLAR_VERSION="$(basename "$PG_VER_DIR")"
  command -v node >/dev/null 2>&1 \
    || { echo "ERROR: node is required to relocate the PostgreSQL binaries (native/pg-relocation.js)" >&2; exit 1; }
  node "$SCRIPT_DIR/../native/pg-relocation.js" patch "$PGSQL_DIR" "$PG_CELLAR_VERSION"

  # Re-sign all binaries and dylibs (install_name_tool invalidates signatures)
  echo "Re-signing binaries and libraries..."
  for bin in "$PGSQL_DIR"/bin/*; do
    codesign --force -s - "$bin" 2>/dev/null || true
  done
  for lib in "$PGSQL_DIR"/lib/*.dylib; do
    codesign --force -s - "$lib" 2>/dev/null || true
  done
  for ext in "$PGSQL_DIR"/lib/postgresql/*.dylib; do
    codesign --force -s - "$ext" 2>/dev/null || true
  done

  # Prove the relocation and pgvector on the signed bundle before anything
  # ships it (skip with PGSQL_BUNDLE_SELFTEST=0).
  selftest_pgsql_bundle "$PGSQL_DIR" "$PG_VERSION"

  # Verify no @@HOMEBREW_PREFIX@@ references remain
  local remaining
  remaining=$(grep -rl "@@HOMEBREW_PREFIX@@" "$PGSQL_DIR" 2>/dev/null | head -5 || true)
  if [ -n "$remaining" ]; then
    echo "WARNING: Some files still contain @@HOMEBREW_PREFIX@@ references:"
    echo "$remaining"
  fi

  # Clean up
  rm -rf "$TMP_BREW"

  echo "PostgreSQL bundle ready:"
  du -sh "$PGSQL_DIR"
  echo "  Binaries: $(ls "$PGSQL_DIR/bin/" | tr '\n' ' ')"
  echo "  Libraries: $(ls "$PGSQL_DIR/lib/"*.dylib 2>/dev/null | wc -l | tr -d ' ') dylibs"
}

case "${1:-all}" in
  object-store)
    download_object_store
    ;;
  ollama)
    download_ollama
    ;;
  uv)
    download_uv
    ;;
  pgsql)
    download_pgsql
    ;;
  all)
    download_object_store
    download_ollama
    download_uv
    download_pgsql
    ;;
  *)
    echo "Usage: $0 [object-store|ollama|uv|pgsql|all]"
    exit 1
    ;;
esac

echo ""
echo "Binary download complete."
echo "Contents of $BIN_DIR:"
ls -lh "$BIN_DIR/" 2>/dev/null || echo "  (empty)"
