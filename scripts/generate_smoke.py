#!/usr/bin/env python3
"""End-to-end smoke test of the Generate door against a LIVE deployment.

Drives the same requests the Generate upload tab makes, through the
public API (ADR-055 device-code login, no password in the terminal):

  1. wait for the deployment to answer (it may be rebuilding)
  2. GET  /api/generate/availability          -> the door must be open
  3. device-code login (or --api-key / $LATENTLAB_API_KEY / cached key)
  4. GET  /api/v1/auth/me/settings            -> the embedding pair this
                                                 build will embed with
  5. POST /api/generate/conversations         -> new conversation
  6. POST .../messages (SSE)                   -> the agent proposes a plan
  7. POST .../approve                          -> 2xx, or the 422 that names
                                                 the settings to fix
  8. GET  .../status every 5 s                 -> until built / build_failed
  9. GET  /api/v2/dataset/{id}/search          -> vectors exist and a query
                                                 embeds with the same pair

Exit codes: 0 pass · 2 door closed · 3 approve refused (422) · 4 build
failed · 5 timeout · 6 auth failed · 7 plan never proposed · 1 other.

Standard library only. Examples:

  python scripts/generate_smoke.py https://latentlab.example.com
  python scripts/generate_smoke.py https://latentlab.example.com \\
      --source-url https://hnrss.org/frontpage --cleanup
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

CACHE_PATH = os.path.expanduser("~/.config/latentlab/generate-smoke.json")


# ---------------------------------------------------------------------------
# HTTP helpers (urllib; SSE read line by line)
# ---------------------------------------------------------------------------


class Api:
    def __init__(self, base: str, api_key: Optional[str] = None, timeout: float = 60):
        self.base = base.rstrip("/")
        self.api = self.base + "/api"
        self.api_key = api_key
        self.timeout = timeout

    def _req(self, method: str, path: str, body: Any = None, stream: bool = False):
        url = path if path.startswith("http") else self.api + path
        data = None
        headers = {"Accept": "text/event-stream" if stream else "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        return urllib.request.urlopen(req, timeout=None if stream else self.timeout)

    def call(self, method: str, path: str, body: Any = None) -> Tuple[int, Any]:
        """(status, parsed json | text). Never raises on HTTP errors."""
        try:
            with self._req(method, path, body) as resp:
                raw = resp.read()
                status = resp.status
        except urllib.error.HTTPError as e:
            raw = e.read()
            status = e.code
        text = raw.decode("utf-8", "replace")
        try:
            return status, json.loads(text) if text else None
        except ValueError:
            return status, text

    def stream(self, path: str, body: Any, hard_timeout: float):
        """Yield (event, payload) from an SSE response until done/error."""
        deadline = time.monotonic() + hard_timeout
        with self._req("POST", path, body, stream=True) as resp:
            if resp.status >= 300:
                yield "http_error", {"status": resp.status, "text": resp.read().decode("utf-8", "replace")}
                return
            event, data_lines = None, []
            while time.monotonic() < deadline:
                line = resp.readline()
                if not line:
                    break
                line = line.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith(":"):
                    continue  # keepalive comment
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[5:].strip())
                elif line == "":
                    if event is not None:
                        try:
                            payload = json.loads("\n".join(data_lines) or "{}")
                        except ValueError:
                            payload = {"raw": "\n".join(data_lines)}
                        yield event, payload
                        if event in ("done", "error"):
                            return
                    event, data_lines = None, []
            yield "stream_timeout", {}


def detail_of(payload: Any) -> str:
    if isinstance(payload, dict):
        d = payload.get("detail", payload)
        return d if isinstance(d, str) else json.dumps(d)
    return str(payload)[:600]


def say(msg: str) -> None:
    print(msg, flush=True)


def fail(code: int, msg: str) -> "NoReturn":  # type: ignore[name-defined]
    say(f"\nFAIL: {msg}")
    sys.exit(code)


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def wait_for_site(api: Api, wait_up: int) -> None:
    deadline = time.monotonic() + wait_up
    attempt = 0
    while True:
        attempt += 1
        try:
            status, manifest = api.call("GET", "/")
        except Exception as e:  # DNS / connection refused while rebuilding
            status, manifest = 0, str(e)
        if status == 200:
            version = manifest.get("version") if isinstance(manifest, dict) else None
            say(f"[site] {api.base} is up (API version {version or '?'})")
            return
        if time.monotonic() > deadline:
            fail(5, f"{api.base} did not answer within {wait_up}s (last: {status} {str(manifest)[:120]})")
        if attempt == 1 or attempt % 6 == 0:
            say(f"[site] waiting for {api.base} … (last: {status or 'no connection'})")
        time.sleep(10)


def check_availability(api: Api) -> Dict[str, Any]:
    status, av = api.call("GET", "/generate/availability")
    if status != 200 or not isinstance(av, dict):
        fail(2, f"GET /api/generate/availability -> {status} {detail_of(av)}")
    if not av.get("available"):
        fail(2, "the Generate door is closed on this deployment: " + "; ".join(av.get("reasons") or []))
    say("[door] Generate is available; caps: " + json.dumps(av.get("caps") or {})[:300])
    return av


def load_cached_key(base: str) -> Optional[str]:
    try:
        with open(CACHE_PATH) as f:
            return (json.load(f).get(base) or {}).get("api_key")
    except Exception:
        return None


def save_cached_key(base: str, key: str) -> None:
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    data: Dict[str, Any] = {}
    try:
        with open(CACHE_PATH) as f:
            data = json.load(f)
    except Exception:
        pass
    data[base] = {"api_key": key, "saved_at": int(time.time())}
    with open(CACHE_PATH, "w") as f:
        json.dump(data, f, indent=2)
    os.chmod(CACHE_PATH, 0o600)


def device_login(api: Api) -> str:
    status, start = api.call("POST", "/v1/auth/device/start", {"client_name": "generate-smoke"})
    if status != 200 or not isinstance(start, dict):
        fail(6, f"device/start -> {status} {detail_of(start)}")
    say("\n=== Sign-in required ===")
    say(f"Open {start['verification_url']} in your browser, sign in if prompted,")
    say(f"and enter the code:  {start['user_code']}")
    say("(waiting for approval …)\n")
    interval = int(start.get("interval") or 5)
    deadline = time.monotonic() + int(start.get("expires_in") or 900)
    while time.monotonic() < deadline:
        time.sleep(interval)
        status, poll = api.call("POST", "/v1/auth/device/poll", {"device_code": start["device_code"]})
        state = (poll or {}).get("status") if isinstance(poll, dict) else None
        if state == "approved":
            return poll["api_key"]
        if state in ("expired", "denied"):
            fail(6, f"device flow {state}")
    fail(6, "device flow timed out")


def authenticate(api: Api, explicit_key: Optional[str]) -> None:
    key = explicit_key or os.environ.get("LATENTLAB_API_KEY") or load_cached_key(api.base)
    if key:
        api.api_key = key
        status, me = api.call("GET", "/v1/auth/me")
        if status == 200:
            say(f"[auth] signed in as {me.get('email')} (role {me.get('role', '?')})")
            return
        say(f"[auth] stored key rejected ({status}); starting device-code login")
    api.api_key = device_login(api)
    save_cached_key(api.base, api.api_key)
    status, me = api.call("GET", "/v1/auth/me")
    if status != 200:
        fail(6, f"/v1/auth/me -> {status} {detail_of(me)}")
    say(f"[auth] signed in as {me.get('email')} (key cached at {CACHE_PATH})")


def report_embedding_pair(api: Api) -> None:
    status, s = api.call("GET", "/v1/auth/me/settings")
    if status != 200 or not isinstance(s, dict):
        say(f"[pair] could not read settings ({status}); continuing")
        return
    eff = s.get("effective_settings") or {}
    mine = s.get("user_settings") or {}
    provider, model = eff.get("embedding_provider"), eff.get("embedding_model")
    pinned = [k for k in ("embedding_provider", "embedding_model") if k in mine]
    origin = "pinned in YOUR AI Settings" if pinned else "the deployment default"
    say(f"[pair] this build embeds with {provider or '?'}/{model or '?'} ({origin})")
    if pinned and (not mine.get("embedding_model") or not mine.get("embedding_provider")):
        say("[pair] WARNING: your AI Settings pin only half of the pair — the approve step "
            "below should refuse with a 422 naming the fix (that is the guard working).")


def run_turn(api: Api, conv_id: int, message: str, turn_timeout: float) -> Dict[str, Any]:
    say(f"[agent] > {message[:120]}{'…' if len(message) > 120 else ''}")
    final: Dict[str, Any] = {}
    text_chars = 0
    for event, payload in api.stream(f"/generate/conversations/{conv_id}/messages", {"message": message}, turn_timeout):
        if event == "http_error":
            fail(1, f"messages -> {payload['status']} {payload['text'][:400]}")
        elif event == "tool_start":
            say(f"[agent]   tool {payload.get('name')}: {str(payload.get('preview') or '')[:100]}")
        elif event == "tool_end":
            ok = payload.get("ok")
            say(f"[agent]   {'ok ' if ok else 'ERR'} {payload.get('name')}: {str(payload.get('result_preview') or '')[:140]}")
        elif event == "text_delta":
            text_chars += len(payload.get("chunk") or "")
        elif event == "retry":
            say(f"[agent]   retry {payload.get('attempt')} in {payload.get('delay_seconds')}s: {payload.get('reason')}")
        elif event == "error":
            fail(1, f"turn error [{payload.get('code')}]: {payload.get('message')}")
        elif event == "stream_timeout":
            fail(5, "the planning turn did not finish in time")
        elif event == "done":
            final = payload
    say(f"[agent] turn done ({text_chars} chars of reply, stop={final.get('stop_reason', '?')})")
    return final


def get_conversation(api: Api, conv_id: int) -> Dict[str, Any]:
    status, conv = api.call("GET", f"/generate/conversations/{conv_id}")
    if status != 200 or not isinstance(conv, dict):
        fail(1, f"GET conversation -> {status} {detail_of(conv)}")
    return conv


def wait_for_build(api: Api, conv_id: int, build_timeout: float) -> Dict[str, Any]:
    deadline = time.monotonic() + build_timeout
    last_line = ""
    while time.monotonic() < deadline:
        status, st = api.call("GET", f"/generate/conversations/{conv_id}/status")
        if status != 200 or not isinstance(st, dict):
            say(f"[build] status -> {status} {detail_of(st)[:200]}")
            time.sleep(5)
            continue
        jobs = st.get("jobs") or {}
        line = (f"[build] {st.get('conversation_status')} · dataset {st.get('dataset_status')} · "
                f"jobs queued {jobs.get('queued', 0)} running {jobs.get('running', 0)} "
                f"done {jobs.get('done', 0)} failed {jobs.get('failed', 0)} · collected {st.get('collected')}")
        if line != last_line:
            say(line)
            last_line = line
        if st.get("conversation_status") in ("built", "build_failed", "dataset_deleted"):
            return st
        time.sleep(5)
    fail(5, f"build did not finish within {build_timeout}s")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("base_url", help="deployment root, e.g. https://latentlab.example.com")
    p.add_argument("--api-key", help="personal API key (else $LATENTLAB_API_KEY, else cached, else device login)")
    p.add_argument("--source-url", default="https://news.ycombinator.com/rss",
                   help="the one feed/page the plan should collect (default: Hacker News RSS)")
    p.add_argument("--brief", help="override the whole brief sent to the agent")
    p.add_argument("--wait-up", type=int, default=900, help="seconds to wait for the site to answer")
    p.add_argument("--turn-timeout", type=int, default=600, help="seconds per planning turn")
    p.add_argument("--build-timeout", type=int, default=1500, help="seconds for the build")
    p.add_argument("--max-turns", type=int, default=3, help="planning turns before giving up")
    p.add_argument("--cleanup", action="store_true", help="delete the dataset and conversation afterwards")
    args = p.parse_args()

    api = Api(args.base_url)
    wait_for_site(api, args.wait_up)
    check_availability(api)
    authenticate(api, args.api_key)
    report_embedding_pair(api)

    stamp = time.strftime("%Y-%m-%d %H:%M")
    title = f"Generate smoke {stamp}"
    status, created = api.call("POST", "/generate/conversations", {"title": title})
    if status != 200 or not isinstance(created, dict):
        fail(1, f"POST /generate/conversations -> {status} {detail_of(created)}")
    conv_id = int(created["conversation_id"])
    say(f"[conv] conversation {conv_id} created")

    brief = args.brief or (
        f"Build a small test dataset from exactly one source: {args.source_url}. "
        "Use the web_fetch collector on that URL only (one page, no pagination, no other sources). "
        f"Title it '{title}'. Do not ask me any questions and do not browse further: "
        "call propose_plan now."
    )
    conv: Dict[str, Any] = {}
    for turn in range(1, args.max_turns + 1):
        run_turn(api, conv_id, brief if turn == 1 else
                 "Yes. Please call propose_plan now with that single web_fetch source; no more questions.",
                 args.turn_timeout)
        conv = get_conversation(api, conv_id)
        if conv.get("status") == "plan_proposed" and (conv.get("plan") or {}).get("sources"):
            break
        say(f"[plan] not proposed yet (status {conv.get('status')}); nudging (turn {turn}/{args.max_turns})")
    else:
        fail(7, "the agent never proposed a plan")
    plan = conv["plan"]
    say(f"[plan] '{plan.get('title')}' with {len(plan['sources'])} source(s):")
    for s in plan["sources"]:
        say(f"[plan]   {s.get('collector')} {json.dumps(s.get('params') or {})[:200]}")

    status, approved = api.call("POST", f"/generate/conversations/{conv_id}/approve", {})
    if status == 422:
        fail(3, "approve refused (this is the embedding-pair guard):\n  " + detail_of(approved))
    if status >= 300:
        fail(1, f"approve -> {status} {detail_of(approved)}")
    say(f"[approve] accepted: {json.dumps(approved)[:200]}")

    st = wait_for_build(api, conv_id, args.build_timeout)
    dataset_id = st.get("dataset_id")
    if st.get("conversation_status") != "built":
        rf = st.get("root_failure") or {}
        fail(4, f"build ended as {st.get('conversation_status')}: "
                f"{rf.get('kind', '?')}: {rf.get('error', '(no root failure recorded)')}")
    jobs = st.get("jobs") or {}
    embed_done = ((jobs.get("counts") or {}).get("embed") or {}).get("done", 0)
    say(f"[build] built · {st.get('collected')} items collected · embed jobs done {embed_done} · "
        f"failed jobs {jobs.get('failed', 0)}" + (f" · skipped urls {st.get('skipped_urls')}" if st.get("skipped_urls") else ""))
    if jobs.get("failed"):
        fail(4, f"{jobs.get('failed')} job(s) failed: {json.dumps((jobs.get('recent_failures') or [])[:2])[:600]}")

    query = "technology"
    status, hits = api.call("GET", f"/v2/dataset/{dataset_id}/search?{urllib.parse.urlencode({'query': query, 'k': 3})}")
    if status != 200:
        fail(4, f"v2 search -> {status} {detail_of(hits)}  (query embedding uses the frozen pair)")
    rows = hits if isinstance(hits, list) else (hits or {}).get("results") or (hits or {}).get("items") or []
    say(f"[search] '{query}' -> {len(rows)} hit(s): " +
        "; ".join(str((r.get('title') or r.get('text') or '')[:50]) for r in rows[:3] if isinstance(r, dict)))
    if not rows:
        fail(4, "search returned no rows — no vectors were stored")

    say(f"\nPASS: dataset {dataset_id} built and searchable — {api.base}/app/dataset/{st.get('dataset_slug')}")

    if args.cleanup:
        s1, _ = api.call("DELETE", f"/dataset/{dataset_id}")
        s2, _ = api.call("DELETE", f"/generate/conversations/{conv_id}")
        say(f"[cleanup] dataset delete -> {s1}; conversation delete -> {s2}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
