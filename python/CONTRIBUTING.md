# Contributing to the `latentlab` package

This package's first user-facing surface is the `latentlab.mcp`
submodule — a thin wrapper around the LatentLab REST API. The
trickiness is at the edges: URL drift, multipart body shape under
`httpx.AsyncClient`, and field-name translation between user-facing
concept names and the processor schema. Every bug shipped in this
package during the 0.1.x series fell into one of three classes; for
each one a regression test exists that catches it before review.

This doc captures that test pattern so a new endpoint doesn't
reintroduce them.

## The three failure classes (and what catches each)

### 1. Client calls a path that doesn't exist on the server

Shipped on 0.1.0 — `upload_csv` hit `/upload-csv` (which doesn't exist;
the real route is `/upload/sheet`); `search` hit `/search` (real:
`/dataset/{id}/qa-search`); `list_datasets` hit `/datasets` (real:
`/dataset`). Every call returned 404 and the agent silently surfaced
"upload failed."

**Test:** `tests/test_mcp_url_parity.py` statically extracts every
URL the client builds and every route the server registers, then
asserts the client set is a subset of the server set. Path params
are normalised to `{X}` so `/dataset/{dataset_id}` matches
`/dataset/{id}`. No new code needed when adding a route — the regex
sweep picks it up automatically. The test fails with a punch list
of missing paths.

### 2. Wrong body shape on a path that exists

Shipped on 0.1.2 — `upload_csv` posted to `/upload/sheet` with the
correct path but the field_map used user-facing concept names
(`embedding`, `color_assignment`, …). The server expects processor
names (`text`, `group`, …). Every row failed `KeyError: 'text'`
during embedding; three datasets ingested zero objects.

**Test:** `tests/test_mcp_field_map.py` pins the translation, the
"drop unknown concepts" behavior, and the fallback heuristic that
guarantees `text` is always mapped even when `/infer_columns`
returns nothing useful.

If you add a new endpoint that translates between schemas, pin the
translation here in the same shape: stub `_authed_post` with a
canned response, call the client method, assert the keys of the
outgoing payload are a subset of the processor schema.

### 3. Sync/async transport-shape mismatch

Shipped on 0.1.6 — `upload_folder` built its multipart body as
`files=[...]` + `data=[(key, val), ...]`. httpx 0.28.x sees the
list-of-tuples `data=` and builds an `IteratorByteStream` (sync-only).
`AsyncClient.post()` rejects the body with "Attempted to send an
sync request with an AsyncClient instance."

**Test:** `tests/test_mcp_upload_folder.py` intercepts the request
at the transport layer via `httpx.MockTransport` and asserts the
request stream's MRO includes `AsyncByteStream`. The only body shape
that satisfies this with repeated form keys is to fold everything
into `files=` (using `(None, value, None)` tuples for non-file parts).
Avoid `data=[(...)]`.

If you add a new endpoint that uses multipart, copy the pattern from
`test_upload_folder_produces_async_compatible_body` and adapt the
file staging.

## Adding a new endpoint

1. **Read the FastAPI route** in `app_server/main.py` (or the auth
   sub-routers under `app_server/api/v1/auth/`). Note its body shape
   exactly — including which fields are repeated, which are scalars,
   and which canonical names it expects.
2. **Add a client method** to `python/src/latentlab/mcp/client.py`.
   Re-use `_authed_get` / `_authed_post` for JSON bodies. Use the
   "everything in `files=`" pattern for multipart.
3. **Register the tool** in `python/src/latentlab/mcp/server.py`:
   add a `mcp_types.Tool(...)` entry to `list_tools()` and a
   dispatch branch in `call_tool()`. Description text is what the
   LLM reads when deciding to call the tool — be imperative and
   example-driven.
4. **Run `pytest tests/test_mcp_url_parity.py`.** The path-parity
   test should pass without any test change — if it fails, your
   client is calling a non-existent server path.
5. **If the endpoint uses multipart:** add a transport-shape test
   modelled on `test_mcp_upload_folder.py`.
6. **If the endpoint translates between schemas:** add a body-shape
   test modelled on `test_mcp_field_map.py`.
7. **Bump `version` in `mcp/pyproject.toml`** so users know to
   reinstall after pulling.
8. **Note in the commit message that this is client-side only**
   (no server redeploy needed) unless you also changed the server,
   in which case call out which containers need rebuilding.

## Diagnosing in production

When an agent reports a failure, run these in order — they
correspond to the three failure classes above:

```bash
# 1. Did the request reach a real endpoint?
docker logs --since 5m latentlab_app_server | grep -E "404|405"

# 2. If the path is correct but the request failed, capture the body
#    the server received. The processing-server logs show the
#    converted_data shape — if 'text' is missing, it's a field_map bug.
docker logs --since 5m latentlab_processing_server | grep -E "Failed to process item|KeyError"

# 3. If neither — and you see "Attempted to send a sync request" in
#    the MCP host's logs — it's the httpx body-shape bug. Check that
#    every multipart endpoint uses the all-in-files pattern.
```

The MCP host (Claude Code / Claude Desktop) caches the Python module
between sessions. After `pip install -e ./mcp --upgrade`, the MCP
process is still holding the old bytecode until the host restarts.
**Quit the MCP host fully** (cmd-Q on macOS), don't just close the
conversation. Use the `latentlab_version` tool to confirm which build
is actually loaded.

## Versioning

Pre-1.0, follow the rolling 0.1.x pattern: every user-visible change
to client behavior bumps the patch number. Once we reach 1.0 (after
this `Ph15` branch lands on `dev`), revert to standard semver.
