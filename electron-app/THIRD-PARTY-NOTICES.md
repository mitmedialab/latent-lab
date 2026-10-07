# Third-party notices — desktop app

The macOS desktop builds (`Latent Lab.app`, `filescape.app`) bundle third-party
software. This file lists every bundled component, its license and where its
source lives. It ships inside the app at
`Contents/Resources/app/THIRD-PARTY-NOTICES.md`.

The list is derived from `scripts/download-binaries.sh`, which fetches these
components at build time, and `test/third-party-notices.test.js` fails if the
script's pins and this file disagree.

Latent Lab's own code is MIT-licensed (see `LICENSE` at the repository root;
in the app, `Contents/Resources/app/latentlab/LICENSE`).
That license covers Latent Lab only; each component below remains under its
own license.

## Bundled binaries

| Component | Version bundled | License | Upstream |
|---|---|---|---|
| MinIO server (`bin/minio`) | latest release at build time (`minio --version` prints it) | AGPL-3.0 | https://github.com/minio/minio |
| MinIO client (`bin/mc`) | latest release at build time (`mc --version` prints it) | AGPL-3.0 | https://github.com/minio/mc |
| Ollama (`bin/ollama-dist/`) | v0.18.2 | MIT | https://github.com/ollama/ollama |
| uv (`bin/uv`) | 0.7.12 | MIT OR Apache-2.0 | https://github.com/astral-sh/uv |
| PostgreSQL (`bin/pgsql/`) | 16 (Homebrew bottle `postgresql@16`) | PostgreSQL | https://www.postgresql.org/ftp/source/ |
| pgvector (`bin/pgsql/lib/postgresql/vector.dylib`) | 0.8.6, built from source | PostgreSQL | https://github.com/pgvector/pgvector |
| Electron | see `package.json` | MIT | https://github.com/electron/electron |
| Chromium (inside Electron) | per the Electron release | BSD-3-Clause and others | https://chromium.googlesource.com/chromium/src |
| Node.js (inside Electron) | per the Electron release | MIT | https://github.com/nodejs/node |

Ollama's archive carries its own bundled libraries (llama.cpp / ggml and MLX,
both MIT). Electron's `LICENSES.chromium.html`, included in every Electron
build, is the full notice set for Chromium and its dependencies.

## Libraries bundled with PostgreSQL

`download-binaries.sh` copies these shared libraries from Homebrew bottles into
`bin/pgsql/lib/` so the bundled PostgreSQL runs on a Mac without Homebrew.

| Library | Homebrew formula | License | Upstream |
|---|---|---|---|
| `libssl`, `libcrypto` | `openssl@3` | Apache-2.0 | https://github.com/openssl/openssl |
| `libicui18n`, `libicuuc`, `libicudata` | `icu4c@78` | Unicode-3.0 | https://github.com/unicode-org/icu |
| `libintl` | `gettext` | LGPL-2.1-or-later | https://ftp.gnu.org/gnu/gettext/ |
| `libgssapi_krb5`, `libkrb5`, `libk5crypto`, `libkrb5support`, `libcom_err` | `krb5` | MIT | https://github.com/krb5/krb5 |
| `liblz4` | `lz4` | BSD-2-Clause | https://github.com/lz4/lz4 |
| `libzstd` | `zstd` | BSD-3-Clause OR GPL-2.0-only | https://github.com/facebook/zstd |
| `libreadline` | `readline` | GPL-3.0-or-later | https://ftp.gnu.org/gnu/readline/ |

The exact version of each Homebrew bottle is fixed by the `sha256` pinned next
to its `fetch_bottle` line in `scripts/download-binaries.sh`.

## Source code for the copyleft components

Three of the components above are distributed under copyleft licenses that
require the Corresponding Source to be available to anyone who receives the
binary (GNU AGPL-3.0 §6, GNU GPL-3.0 §6, GNU LGPL-2.1 §6):

- **MinIO server and MinIO client** (AGPL-3.0) — unmodified upstream release
  binaries. Source for every release: https://github.com/minio/minio and
  https://github.com/minio/mc (check out the tag reported by `--version`).
- **GNU readline** (GPL-3.0-or-later) — unmodified, from the Homebrew
  `readline` bottle. Source: https://ftp.gnu.org/gnu/readline/
- **GNU gettext runtime, `libintl`** (LGPL-2.1-or-later) — unmodified, from the
  Homebrew `gettext` bottle. Source: https://ftp.gnu.org/gnu/gettext/

These components are bundled as separate, unmodified programs and libraries;
the only change made to them is rewriting the install paths of the shared
libraries (`install_name_tool`) and re-signing them, as
`scripts/download-binaries.sh` shows. The scripts needed to rebuild the
bundle from that source are in this repository.

If you distribute a build of this app, you are the distributor of these
components and the obligation to keep their source available is yours.

## Everything else in the bundle

- **The web client** (`latentlab/client-standalone/`) is the Next.js standalone
  build of `client/`, with its production `node_modules`. Those packages and
  their licenses are listed under "Third-Party Components" in the repository
  `README.md`.
- **The Python services** (`latentlab/app_server`, `processing_server`,
  `ocr_parser_service`, `shared`, `sql`) are Latent Lab's own source. Their
  Python dependencies are not in the bundle: `uv` installs them on first run.
  `ocr_parser_service/custom_docling/` is a vendored copy of docling (MIT);
  see `NOTICE` at the repository root (in the app, beside `LICENSE`).
