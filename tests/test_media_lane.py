"""The v2 media embedding lane without a database (ADR-080):

- ``fetch_media`` — data URLs (the encoded length bounded before decoding),
  ``storage://`` keys (only under the dataset's own prefixes), http(s)
  through the SSRF guard (``shared.safe_http.safe_get``, stubbed here) with
  the timeout and the byte cap, content-type / suffix mime, textual bodies
  refused, local paths refused unless allowed; never raises;
- ``space_capabilities`` — the registry / provider / chat-model matrix and
  the ``image_embedding_method`` preference order;
- ``aggregate_item_vector`` — the ``blend`` / ``image_only`` item policy;
- ``_embed_texts`` routes a joint-space model's text through the vision
  provider's text encoder (with the Nomic prefix where it applies);
- ``chat_supports_vision`` and the message shapes;
- the top-down labeller sends sampled images to a vision-capable chat
  model (stubbed), and only titles / text to one that cannot see.
"""

from __future__ import annotations

import base64
import importlib
import types

import pytest

pytest.importorskip("sqlalchemy")


class _Mods:
    """Live module objects, resolved at run time (other suites evict and
    re-import ``shared.*``)."""

    @property
    def media(self):
        return importlib.import_module("shared.ingest.media")

    @property
    def steps(self):
        return importlib.import_module("shared.ingest.steps")

    @property
    def vision_chat(self):
        return importlib.import_module("shared.ai_client.vision_chat")

    @property
    def td(self):
        return importlib.import_module("shared.analysis.topics_top_down")


mods = _Mods()

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


class _Space:
    def __init__(self, provider="openai", model="text-embedding-3-small", id=1, coverage=None, dims=0):
        self.provider = provider
        self.model = model
        self.id = id
        self.dataset_id = 7
        self.dims = dims
        self.modality_coverage = coverage or ["text"]


# ─────────────────────────────────────────────────────────────────────
# fetch_media
# ─────────────────────────────────────────────────────────────────────


class _Resp:
    """What the guarded fetch answers: a status, case-insensitive headers
    and a body. ``chunk`` is kept for the streamed-cap case (the guard cuts
    a stream once it passes the cap)."""

    def __init__(self, status=200, headers=None, body=b"", chunk=64 * 1024):
        self.status_code = status
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._body = body
        self._chunk = chunk

    def get(self, name, default=None):
        return self.headers.get(name.lower(), default)


def _fake_requests(monkeypatch, resp=None, raise_exc=None):
    """Stand in for ``shared.safe_http.safe_get`` (the only way the lane
    reaches the network): records the call, raises what the guard would,
    applies the byte cap the way the guard does."""
    calls = []
    safe_http = importlib.import_module("shared.safe_http")

    def _get(url, *, timeout=None, max_bytes=None, headers=None, max_redirects=None):
        calls.append({"url": url, "stream": True, "timeout": timeout, "max_bytes": max_bytes})
        if raise_exc is not None:
            raise raise_exc
        declared = resp.get("Content-Length")
        if declared and str(declared).isdigit() and int(declared) > max_bytes:
            raise safe_http.ResponseTooLarge(f"declared {declared} bytes > {max_bytes}")
        if len(resp._body) > max_bytes:
            raise safe_http.ResponseTooLarge(f"body exceeds {max_bytes} bytes")
        return resp.status_code, resp, resp._body

    monkeypatch.setattr(safe_http, "safe_get", _get)
    return calls


def test_fetch_data_url_base64_and_percent_encoded():
    media = mods.media
    b64 = base64.b64encode(PNG).decode()
    data, mime = media.fetch_media(f"data:image/png;base64,{b64}")
    assert data == PNG and mime == "image/png"
    data, mime = media.fetch_media("data:image/gif,%47%49%46")
    assert data == b"GIF" and mime == "image/gif"
    assert media.fetch_media("data:text/plain;base64,aGk=") == (None, "not an image (data URL text/plain)")
    assert media.fetch_media("data:image/png;base64,")[0] is None
    assert media.fetch_media("data:nonsense")[0] is None


def test_fetch_data_url_is_bounded_before_decoding(monkeypatch):
    media = mods.media
    decoded = []
    real = media.base64.b64decode
    monkeypatch.setattr(media.base64, "b64decode", lambda *a, **k: decoded.append(1) or real(*a, **k))
    huge = "A" * (100 * 4 // 3 + 400)
    data, reason = media.fetch_media(f"data:image/png;base64,{huge}", max_bytes=100)
    assert data is None and "too large" in reason and decoded == []
    data, reason = media.fetch_media("data:image/png," + "%41" * 400, max_bytes=100)
    assert data is None and "too large" in reason
    # Within the bound the payload is decoded and the decoded size still checked.
    b64 = base64.b64encode(b"x" * 90).decode()
    assert media.fetch_media(f"data:image/png;base64,{b64}", max_bytes=100) == (b"x" * 90, "image/png")
    b64 = base64.b64encode(b"x" * 101).decode()
    assert media.fetch_media(f"data:image/png;base64,{b64}", max_bytes=100)[0] is None


def test_fetch_storage_key_through_get_file(monkeypatch):
    media = mods.media
    import sys

    fake_ops = types.ModuleType("shared.storage.operations")
    reads = []
    fake_ops.get_file = lambda key: reads.append(key) or (PNG if key == "v2/raw/9/pic.webp" else None)
    monkeypatch.setitem(sys.modules, "shared.storage.operations", fake_ops)
    prefixes = media.storage_prefixes_for(9, "demo")
    assert prefixes == ["v2/raw/9/", "data/demo/"]
    assert media.fetch_media("storage://v2/raw/9/pic.webp", storage_prefixes=prefixes) == (PNG, "image/webp")
    data, reason = media.fetch_media("storage://v2/raw/9/missing.png", storage_prefixes=prefixes)
    assert data is None and "not in storage" in reason
    # Only the dataset's own prefixes; nothing is read for a key outside them,
    # a traversal, or when the caller named no prefixes at all.
    for ref, kw in (
        ("storage://v2/raw/10/pic.webp", {"storage_prefixes": prefixes}),
        ("storage://data/other/pic.webp", {"storage_prefixes": prefixes}),
        ("storage://v2/raw/9/../10/pic.webp", {"storage_prefixes": prefixes}),
        ("storage://v2/raw/9/pic.webp", {}),
    ):
        data, reason = media.fetch_media(ref, **kw)
        assert data is None, ref
    assert reads == ["v2/raw/9/pic.webp", "v2/raw/9/missing.png"]


def test_fetch_http_mime_from_header_then_suffix(monkeypatch):
    media = mods.media
    calls = _fake_requests(monkeypatch, _Resp(headers={"Content-Type": "image/webp; charset=binary"}, body=PNG))
    assert media.fetch_media("https://img.example/a.png") == (PNG, "image/webp")
    assert calls[0]["stream"] is True and calls[0]["timeout"] == media.DEFAULT_IMAGE_FETCH_TIMEOUT

    _fake_requests(monkeypatch, _Resp(headers={"Content-Type": "application/octet-stream"}, body=PNG))
    assert media.fetch_media("https://img.example/a.jpg")[1] == "image/jpeg"
    _fake_requests(monkeypatch, _Resp(headers={}, body=PNG))
    assert media.fetch_media("https://img.example/no-suffix")[1] == media.DEFAULT_MIME


def test_fetch_http_refuses_text_bodies_statuses_and_empty(monkeypatch):
    media = mods.media
    _fake_requests(monkeypatch, _Resp(headers={"Content-Type": "text/html"}, body=b"<html>login</html>"))
    data, reason = media.fetch_media("https://img.example/a.png")
    assert data is None and "text/html" in reason
    _fake_requests(monkeypatch, _Resp(status=404))
    assert media.fetch_media("https://img.example/a.png") == (None, "HTTP 404")
    _fake_requests(monkeypatch, _Resp(headers={"Content-Type": "image/png"}, body=b""))
    assert media.fetch_media("https://img.example/a.png") == (None, "empty response")


def test_fetch_http_byte_cap_declared_and_streamed(monkeypatch):
    media = mods.media
    monkeypatch.setenv(media.IMAGE_FETCH_MAX_BYTES_ENV, "100")
    _fake_requests(monkeypatch, _Resp(headers={"Content-Type": "image/png", "Content-Length": "5000"}, body=PNG))
    data, reason = media.fetch_media("https://img.example/big.png")
    assert data is None and "too large" in reason
    # No Content-Length: the stream is cut off once the cap is passed.
    _fake_requests(monkeypatch, _Resp(headers={"Content-Type": "image/png"}, body=b"x" * 300, chunk=50))
    data, reason = media.fetch_media("https://img.example/big.png")
    assert data is None and "too large" in reason
    # An explicit per-call cap wins over the environment.
    _fake_requests(monkeypatch, _Resp(headers={"Content-Type": "image/png"}, body=b"x" * 300, chunk=50))
    assert media.fetch_media("https://img.example/ok.png", max_bytes=1000) == (b"x" * 300, "image/png")


def test_fetch_http_timeout_and_errors_never_raise(monkeypatch):
    media = mods.media
    _fake_requests(monkeypatch, raise_exc=TimeoutError("read timed out"))
    data, reason = media.fetch_media("https://img.example/slow.png", timeout=3)
    assert data is None and reason.startswith("TimeoutError")
    # What the SSRF guard refuses is a reason, never an exception.
    safe_http = importlib.import_module("shared.safe_http")
    _fake_requests(monkeypatch, raise_exc=safe_http.UnsafeUrl("'img.example' resolves to non-public address 10.0.0.1"))
    data, reason = media.fetch_media("https://img.example/a.png")
    assert data is None and reason.startswith("refused:") and "10.0.0.1" in reason
    monkeypatch.setenv(media.IMAGE_FETCH_TIMEOUT_ENV, "12.5")
    calls = _fake_requests(monkeypatch, _Resp(headers={"Content-Type": "image/png"}, body=PNG))
    media.fetch_media("https://img.example/a.png")
    assert calls[0]["timeout"] == 12.5
    monkeypatch.setenv(media.IMAGE_FETCH_TIMEOUT_ENV, "garbage")
    assert media.fetch_timeout() == media.DEFAULT_IMAGE_FETCH_TIMEOUT


def test_fetch_local_paths_only_when_allowed(tmp_path):
    media = mods.media
    p = tmp_path / "pic.png"
    p.write_bytes(PNG)
    assert media.fetch_media(str(p))[0] is None  # a CSV cell must not read the worker's disk
    assert media.fetch_media(f"file://{p}")[0] is None
    assert media.fetch_media(str(p), allow_local=True) == (PNG, "image/png")
    assert media.fetch_media(f"file://{p}", allow_local=True) == (PNG, "image/png")
    assert media.fetch_media(str(tmp_path / "nope.png"), allow_local=True) == (None, "no such file")
    assert media.fetch_media("")[0] is None and media.fetch_media(None)[0] is None
    assert media.fetch_media("ftp://x/y.png")[0] is None


# ─────────────────────────────────────────────────────────────────────
# space_capabilities
# ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def caps_env(monkeypatch):
    """Pin every external probe: provider multimodality by name, the
    vision chat pair, and the deployment's image method."""
    media = mods.media
    state = {"native": set(), "vlm": None, "method": "caption"}
    monkeypatch.setattr(media, "provider_embeds_images", lambda name: name in state["native"])
    vc = mods.vision_chat
    monkeypatch.setattr(vc, "resolve_vision_chat", lambda settings=None: state["vlm"])
    ai = importlib.import_module("shared.ai_client.settings")
    monkeypatch.setattr(ai, "get_image_embedding_method", lambda: state["method"])
    monkeypatch.setattr(ai, "get_include_images", lambda: True)
    monkeypatch.setattr(ai, "get_image_item_policy", lambda: "blend")
    return state


def test_joint_space_model_always_routes_through_its_vision_provider(caps_env):
    media = mods.media
    caps_env["vlm"] = ("openai", "gpt-4o")
    caps = media.space_capabilities(_Space("huggingface", "openai/clip-vit-base-patch32"), {"image_embedding_method": "caption"})
    assert caps["images"] == "joint" and caps["vision_provider"] == "clip"
    caps = media.space_capabilities(_Space("huggingface", "google/siglip2-base-patch16-224"))
    assert (caps["images"], caps["vision_provider"]) == ("joint", "siglip2")
    assert media.modality_coverage_for(_Space("huggingface", "openai/clip-vit-base-patch32")) == ["text", "image"]


def test_native_provider_and_method_preference(caps_env):
    media = mods.media
    caps_env["native"] = {"cohere"}
    caps_env["vlm"] = ("anthropic", "claude-sonnet-4-6")
    # vision → the direct lane first.
    caps = media.space_capabilities(_Space("cohere", "embed-v4.0"), {"image_embedding_method": "vision"})
    assert caps["images"] == "native" and caps["method"] == "vision"
    # caption → the caption first, on the same space.
    caps = media.space_capabilities(_Space("cohere", "embed-v4.0"), {"image_embedding_method": "caption"})
    assert caps["images"] == "caption"
    assert (caps["chat_provider"], caps["chat_model"]) == ("anthropic", "claude-sonnet-4-6")
    # Each falls back to the other rather than leaving the space unused.
    caps_env["vlm"] = None
    caps = media.space_capabilities(_Space("cohere", "embed-v4.0"), {"image_embedding_method": "caption"})
    assert caps["images"] == "native" and "caption lane is not available" in caps["reason"]
    caps_env["native"] = set()
    caps_env["vlm"] = ("openai", "gpt-4o-mini")
    caps = media.space_capabilities(_Space("openai", "text-embedding-3-small"), {"image_embedding_method": "vision"})
    assert caps["images"] == "caption" and "native lane is not available" in caps["reason"]


def test_text_only_space_without_a_vision_model_has_no_lane(caps_env):
    media = mods.media
    caps = media.space_capabilities(_Space("openai", "text-embedding-3-small"), {})
    assert caps["images"] == "none" and "embeds text only" in caps["reason"]
    assert media.modality_coverage_for(_Space("openai", "text-embedding-3-small")) == ["text"]


def test_image_method_precedence_dataset_then_ai_settings_then_default(caps_env, monkeypatch):
    media = mods.media
    assert media.resolve_image_method({"image_embedding_method": "vision"}) == "vision"
    caps_env["method"] = "vision"
    assert media.resolve_image_method({}) == "vision"
    caps_env["method"] = "sideways"
    assert media.resolve_image_method(None) == "caption"
    ai = importlib.import_module("shared.ai_client.settings")

    def _boom():
        raise RuntimeError("no database")

    monkeypatch.setattr(ai, "get_image_embedding_method", _boom)
    monkeypatch.setenv("IMAGE_EMBEDDING_METHOD", "vision")
    assert media.resolve_image_method({}) == "vision"
    monkeypatch.delenv("IMAGE_EMBEDDING_METHOD")
    assert media.resolve_image_method({}) == "caption"
    # include_images and the item policy follow the same ladder.
    assert media.resolve_include_images({"include_images": False}) is False
    assert media.resolve_include_images({}) is True
    assert media.resolve_image_item_policy({"image_item_policy": "image_only"}) == "image_only"
    assert media.resolve_image_item_policy({}) == "blend"
    assert media.resolve_image_item_policy({"image_item_policy": "weird"}) == "blend"


def test_provider_probe_falls_back_to_the_name_table(monkeypatch):
    media = mods.media
    factory = importlib.import_module("shared.ai_client.factory")

    def _no_key(name):
        raise ValueError(f"{name.upper()}_API_KEY must be set")

    monkeypatch.setattr(factory, "create_embedding_client", _no_key)
    assert media.provider_embeds_images("cohere") is True
    assert media.provider_embeds_images("gemini") is True
    assert media.provider_embeds_images("openai") is False
    assert media.provider_embeds_images(None) is False

    class _Client:
        def supports_multimodal_embedding(self):
            return True

    monkeypatch.setattr(factory, "create_embedding_client", lambda name: _Client())
    assert media.provider_embeds_images("anything") is True


# ─────────────────────────────────────────────────────────────────────
# Item vector policy
# ─────────────────────────────────────────────────────────────────────


def test_aggregate_item_vector_policies():
    steps = mods.steps
    text = ("text", 100, [1.0, 0.0])
    image = ("image", None, [0.0, 1.0])
    # Text only: the token-weighted mean, method unchanged.
    v, m = steps.aggregate_item_vector([text, ("text", 300, [0.0, 1.0])])
    assert m == "mean" and v == pytest.approx([0.25, 0.75])
    # blend: the image weighs like one full chunk (300 words).
    v, m = steps.aggregate_item_vector([text, image], "blend")
    assert m == "blend" and v == pytest.approx([0.25, 0.75])
    # image_only: the image IS the item.
    v, m = steps.aggregate_item_vector([text, image], "image_only")
    assert m == "image_only" and v == [0.0, 1.0]
    # image_only without an embedded image degrades to the mean.
    v, m = steps.aggregate_item_vector([text], "image_only")
    assert m == "mean" and v == [1.0, 0.0]
    # Several images under image_only average among themselves.
    v, m = steps.aggregate_item_vector([text, image, ("image", None, [1.0, 1.0])], "image_only")
    assert m == "image_only" and v == pytest.approx([0.5, 1.0])
    with pytest.raises(ValueError):
        steps.aggregate_item_vector([])


# ─────────────────────────────────────────────────────────────────────
# Joint-space text routing and image embedding dispatch
# ─────────────────────────────────────────────────────────────────────


class _FakeVision:
    def __init__(self):
        self.text_calls = []
        self.image_calls = []

    def text_embedding(self, text, model, **kw):
        self.text_calls.append((list(text), model))
        return [[float(len(t)), 1.0] for t in text]

    def image_embedding_batch(self, blobs, model, **kw):
        self.image_calls.append((list(blobs), model))
        return [[float(len(b)), 2.0] for b in blobs]


def test_embed_texts_routes_joint_space_text_through_the_vision_encoder(monkeypatch):
    media, steps = mods.media, mods.steps
    fake = _FakeVision()
    monkeypatch.setattr(media, "_vision_client", lambda provider: fake)
    space = _Space("huggingface", "openai/clip-vit-base-patch32")
    out = steps._embed_texts(space, ["a cat", "two dogs"])
    assert out == [[5.0, 1.0], [8.0, 1.0]]
    assert fake.text_calls == [(["a cat", "two dogs"], "openai/clip-vit-base-patch32")]
    # The Nomic prefix applies when the model needs it.
    out = media.joint_text_vectors(_Space("ollama", "nomic-embed-text"), {"vision_provider": "x"}, ["q"])
    assert fake.text_calls[-1][0] == ["search_query: q"]
    # A non-joint space never touches the vision client.
    monkeypatch.setattr(media, "_vision_client", lambda provider: pytest.fail("vision client built for a text space"))
    factory = importlib.import_module("shared.ai_client.factory")

    class _Client:
        def embedding(self, input, model):
            return [[1.0, 2.0] for _ in input]

    monkeypatch.setattr(factory, "create_embedding_client", lambda name: _Client())
    assert steps._embed_texts(_Space("openai", "text-embedding-3-small"), ["x"]) == [[1.0, 2.0]]


def test_embed_images_dispatches_by_lane(monkeypatch):
    media = mods.media
    fake = _FakeVision()
    monkeypatch.setattr(media, "_vision_client", lambda provider: fake)
    space = _Space("huggingface", "openai/clip-vit-base-patch32")
    out = media.embed_images(space, {"images": "joint", "vision_provider": "clip"}, [(b"abc", "image/png")])
    assert out == [[3.0, 2.0]] and fake.image_calls[0][1] == space.model

    class _Native:
        def __init__(self):
            self.items = None

        async def multimodal_embedding_batch_async(self, items, model, **kw):
            self.items = (items, model)
            return [[float(len(i["image_bytes"])), 3.0] for i in items]

    native = _Native()
    factory = importlib.import_module("shared.ai_client.factory")
    monkeypatch.setattr(factory, "create_embedding_client", lambda name: native)
    out = media.embed_images(_Space("cohere", "embed-v4.0"), {"images": "native"}, [(b"abcd", "image/jpeg")])
    assert out == [[4.0, 3.0]]
    assert native.items[0] == [{"image_bytes": b"abcd", "mime_type": "image/jpeg"}] and native.items[1] == "embed-v4.0"

    class _SingleOnly:
        def multimodal_embedding(self, image_bytes, mime_type, model, **kw):
            return [float(len(image_bytes)), 4.0]

    monkeypatch.setattr(factory, "create_embedding_client", lambda name: _SingleOnly())
    assert media.embed_images(_Space("gemini", "gemini-embedding-2"), {"images": "native"}, [(b"ab", "image/png")]) == [[2.0, 4.0]]
    assert media.embed_images(space, {"images": "native"}, []) == []
    with pytest.raises(RuntimeError):
        media.embed_images(space, {"images": "caption"}, [(b"ab", "image/png")])


def test_caption_images_is_soft_per_image(monkeypatch):
    media = mods.media
    calls = []

    def _one(provider, model, image):
        calls.append((provider, model, image[1]))
        if image[0] == b"bad":
            raise RuntimeError("429")
        return "  a red   bicycle  " if image[0] == b"ok" else ""

    monkeypatch.setattr(media, "_caption_one", _one)
    caps = {"images": "caption", "chat_provider": "openai", "chat_model": "gpt-4o"}
    out = media.caption_images(caps, [(b"ok", "image/png"), (b"bad", "image/png"), (b"", "image/png")])
    assert out == ["a red   bicycle", None, None]
    assert calls[0][:2] == ("openai", "gpt-4o")


# ─────────────────────────────────────────────────────────────────────
# Vision chat helpers
# ─────────────────────────────────────────────────────────────────────


def test_chat_supports_vision_allowlist_and_message_shapes():
    vc = mods.vision_chat
    assert vc.chat_supports_vision("anthropic", "claude-sonnet-4-6")
    assert vc.chat_supports_vision("openai", "gpt-4o-mini")
    assert vc.chat_supports_vision("azure-openai", "gpt-4.1")
    assert vc.chat_supports_vision("openai", "o3")
    assert not vc.chat_supports_vision("openai", "gpt-3.5-turbo")
    assert not vc.chat_supports_vision("ollama", "llava")
    assert not vc.chat_supports_vision("anthropic", "")
    assert not vc.chat_supports_vision(None, None)

    content = vc.build_image_content("anthropic", "look", [(b"ab", "image/png")])
    assert content[0] == {"type": "text", "text": "look"}
    assert content[1]["type"] == "image" and content[1]["source"]["media_type"] == "image/png"
    assert content[1]["source"]["data"] == base64.b64encode(b"ab").decode()
    content = vc.build_image_content("openai", "look", [(b"ab", "image/jpeg")])
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert vc.build_image_content("ollama", "look", [(b"ab", "image/png")]) is None
    assert vc.build_image_content("openai", "look", []) is None


def test_resolve_vision_chat_prefers_dataset_settings(monkeypatch):
    vc = mods.vision_chat
    ai = importlib.import_module("shared.ai_client.settings")
    monkeypatch.setattr(ai, "get_chat_provider", lambda: "openai")
    monkeypatch.setattr(ai, "get_chat_model", lambda: "gpt-4o-mini")
    assert vc.resolve_vision_chat(None) == ("openai", "gpt-4o-mini")
    assert vc.resolve_vision_chat({"chat_provider": "anthropic", "chat_model": "claude-opus-4-1"}) == (
        "anthropic", "claude-opus-4-1",
    )
    monkeypatch.setattr(ai, "get_chat_model", lambda: "gpt-3.5-turbo")
    assert vc.resolve_vision_chat(None) is None


def test_legacy_labeller_helpers_delegate_to_shared(monkeypatch, tmp_path):
    """The legacy top-down labeller keeps its names, backed by the shared
    module (so both engines take the same vision decision)."""
    legacy = pytest.importorskip("processing_server.utils.topics_topdown")
    monkeypatch.setattr(legacy, "get_chat_provider", lambda: "anthropic")
    monkeypatch.setattr(legacy, "get_chat_model", lambda: "claude-sonnet-4-6")
    assert legacy._chat_supports_vision() is True
    monkeypatch.setattr(legacy, "get_chat_model", lambda: "llama3")
    monkeypatch.setattr(legacy, "get_chat_provider", lambda: "ollama")
    assert legacy._chat_supports_vision() is False
    p = tmp_path / "x.png"
    p.write_bytes(PNG)
    roots = [str(tmp_path)]
    assert legacy._image_to_b64(str(p), roots) == (base64.b64encode(PNG).decode(), "image/png")
    assert legacy._image_to_b64(f"file://{p}", roots) == (base64.b64encode(PNG).decode(), "image/png")
    assert legacy._image_to_b64(str(tmp_path / "missing.png"), roots) is None
    assert legacy._image_to_b64("", roots) is None
    # A local ref is never read for a dataset without local roots (a CSV's
    # image column), nor outside the roots it has.
    assert legacy._image_to_b64(str(p)) is None
    assert legacy._image_to_b64(f"file://{p}", None) is None
    outside = tmp_path.parent / "elsewhere.png"
    outside.write_bytes(PNG)
    assert legacy._image_to_b64(str(outside), [str(tmp_path)]) is None
    # The shared helper's default is "no local reads" as well.
    assert mods.vision_chat.image_to_b64(str(p)) is None
    assert mods.vision_chat.image_to_b64(str(p), allow_local=True) is not None


# ─────────────────────────────────────────────────────────────────────
# Top-down labelling with images
# ─────────────────────────────────────────────────────────────────────


def _label_env(monkeypatch, pair, fetch_ok=True):
    td = mods.td
    sent = []

    def _chat(messages):
        sent.append(messages)
        return {"label": "Handwritten Sevens"}

    monkeypatch.setattr(td, "_chat_json_messages", _chat)
    monkeypatch.setattr(td, "_vision_chat_pair", lambda: pair)
    monkeypatch.setattr(
        td, "_fetch_media",
        lambda ref: (PNG, "image/png") if fetch_ok else (None, "HTTP 404"),
    )
    return sent


SAMPLES = [
    {"title": "7_01.png", "text": None, "image": "https://img.example/7_01.png"},
    {"title": "7_02.png", "text": "a digit", "image": "https://img.example/7_02.png"},
    {"title": "notes", "text": "no picture here", "image": None},
]


def test_labeller_sends_images_to_a_vision_capable_chat_model(monkeypatch):
    td = mods.td
    sent = _label_env(monkeypatch, ("anthropic", "claude-sonnet-4-6"))
    assert td._llm_label_cluster(SAMPLES) == "handwritten sevens"
    content = sent[0][0]["content"]
    assert isinstance(content, list)
    assert content[0]["type"] == "text" and "pictures" in content[0]["text"]
    assert "7_02.png: a digit" in content[0]["text"]
    assert [b["type"] for b in content[1:]] == ["image", "image"]  # two refs, the text-only sample adds none


def test_labeller_stays_text_only_without_a_vision_model_or_images(monkeypatch):
    td = mods.td
    sent = _label_env(monkeypatch, None)
    td._llm_label_cluster(SAMPLES)
    assert isinstance(sent[0][0]["content"], str) and "7_01.png" in sent[0][0]["content"]
    # Vision-capable, but every fetch failed → the text prompt.
    sent = _label_env(monkeypatch, ("openai", "gpt-4o"), fetch_ok=False)
    td._llm_label_cluster(SAMPLES)
    assert isinstance(sent[0][0]["content"], str)
    # No image refs at all → the vision pair is never consulted.
    monkeypatch.setattr(td, "_vision_chat_pair", lambda: pytest.fail("no images, no vision lookup"))
    assert td._llm_label_cluster([{"title": "t", "text": "x"}]) == "handwritten sevens"


def test_labeller_caps_the_images_it_sends(monkeypatch):
    td = mods.td
    sent = _label_env(monkeypatch, ("openai", "gpt-4o"))
    many = [{"title": f"{i}.png", "text": None, "image": f"https://img.example/{i}.png"} for i in range(10)]
    td._llm_label_cluster(many)
    assert len(sent[0][0]["content"]) - 1 == td.MAX_LABEL_IMAGES


# ── the paired lane: Nomic text + Nomic vision (ADR-081) ─────────────

class _PairedSpace(_Space):
    def __init__(self, task_type="search_query", provider="ollama", model="nomic-embed-text", **kw):
        super().__init__(provider, model, **kw)
        self.task_type = task_type


@pytest.fixture()
def paired_env(monkeypatch):
    monkeypatch.setenv("OCR_PARSING", "true")
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "true")
    monkeypatch.setattr(mods.media, "provider_embeds_images", lambda provider: False)
    monkeypatch.setattr(mods.vision_chat, "resolve_vision_chat", lambda settings=None: None)


def test_paired_backend_needs_the_parser_and_its_vision_embedder(monkeypatch):
    media = mods.media
    for parsing, vision, expected in (
        ("true", "true", "parser"), ("true", "false", None),
        ("false", "true", None), ("", "", None),
    ):
        monkeypatch.setenv("OCR_PARSING", parsing)
        monkeypatch.setenv("PARSER_VISION_EMBEDS", vision)
        assert media.paired_vision_backend() == expected
    monkeypatch.setenv("OCR_PARSING", "true")
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "true")
    # Only a Nomic text model is declared paired, and only where the backend runs.
    assert media.paired_text_task_for("nomic-embed-text") == "search_query"
    assert media.paired_text_task_for("nomic-ai/nomic-embed-text-v1.5") == "search_query"
    assert media.paired_text_task_for("text-embedding-3-small") is None
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "false")
    assert media.paired_text_task_for("nomic-embed-text") is None


def test_a_paired_space_has_the_paired_lane(paired_env):
    media = mods.media
    caps = media.space_capabilities(_PairedSpace(), {})
    assert caps["images"] == "paired" and caps["vision_backend"] == "parser"
    assert media.modality_coverage_for(_PairedSpace()) == ["text", "image"]


def test_a_nomic_space_without_the_marker_never_gets_the_paired_lane(paired_env):
    """Every Nomic space frozen before this lane: its texts were embedded
    without the alignment prefix, so image vectors must not join it."""
    media = mods.media
    for space in (_PairedSpace(task_type=None), _Space("ollama", "nomic-embed-text")):
        caps = media.space_capabilities(space, {})
        assert caps["images"] == "none"
        assert media.paired_text_prefix(space) == ""
        assert not media.is_paired_space(space)


def test_a_paired_space_without_the_backend_falls_back_to_captions_or_none(paired_env, monkeypatch):
    media = mods.media
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "false")
    assert media.space_capabilities(_PairedSpace(), {})["images"] == "none"
    monkeypatch.setattr(mods.vision_chat, "resolve_vision_chat", lambda settings=None: ("ollama", "llava"))
    caps = media.space_capabilities(_PairedSpace(), {})
    assert caps["images"] == "caption"  # captions are prefixed text: same space


def test_every_text_of_a_paired_space_carries_the_alignment_prefix(monkeypatch):
    steps = mods.steps
    seen = []

    class _Client:
        def embedding(self, input, model):
            seen.append((list(input), model))
            return [[1.0, 2.0] for _ in input]

    import shared.ai_client.factory as factory

    monkeypatch.setattr(factory, "create_embedding_client", lambda provider: _Client())
    steps._embed_texts(_PairedSpace(), ["a chunk", "a search query"])
    assert seen == [(["search_query: a chunk", "search_query: a search query"], "nomic-embed-text")]
    # An unmarked Nomic space keeps embedding exactly what it always did.
    seen.clear()
    steps._embed_texts(_PairedSpace(task_type=None), ["a chunk"])
    assert seen == [(["a chunk"], "nomic-embed-text")]


def test_paired_images_go_to_the_parser_embedder_in_batches(monkeypatch):
    media = mods.media
    calls = []

    def _post(images):
        calls.append(len(images))
        return [[float(len(data)), 1.0] for data, _ in images]

    monkeypatch.setattr(media, "_post_parser_vision_batch", _post)
    images = [(bytes(i + 1), "image/png") for i in range(media.PAIRED_VISION_BATCH + 3)]
    out = media.embed_images(_PairedSpace(), {"images": "paired", "vision_backend": "parser"}, images)
    assert calls == [media.PAIRED_VISION_BATCH, 3]
    assert out == [[float(i + 1), 1.0] for i in range(len(images))]

    # A missing vector, or no backend, raises (the step turns it into a soft miss).
    monkeypatch.setattr(media, "_post_parser_vision_batch", lambda images: [None for _ in images])
    with pytest.raises(RuntimeError, match="0 vector"):
        media.embed_images(_PairedSpace(), {"images": "paired", "vision_backend": "parser"}, images[:2])
    with pytest.raises(RuntimeError, match="no paired vision backend"):
        media.embed_images(_PairedSpace(), {"images": "paired", "vision_backend": None}, images[:1])


def test_the_parser_vision_call_posts_files_and_reads_the_embeddings(monkeypatch):
    media = mods.media
    posted = {}

    class _Response:
        def __init__(self, body):
            self._body = body

        def raise_for_status(self):
            pass

        def json(self):
            return self._body

    def _post(url, files=None, timeout=None):
        posted.update(url=url, names=[f[1][0] for f in files], blobs=[f[1][1] for f in files], timeout=timeout)
        return _Response(posted["body"])

    import requests

    monkeypatch.setattr(requests, "post", _post)
    monkeypatch.setenv("OCR_PARSER_URL", "http://localhost:8085/")
    posted["body"] = {"success": True, "embeddings": [[0.1, 0.2], [0.3, 0.4]]}
    out = media._post_parser_vision_batch([(b"one", "image/png"), (b"two", "image/jpeg")])
    assert out == [[0.1, 0.2], [0.3, 0.4]]
    assert posted["url"] == "http://localhost:8085/embed-image-batch"
    assert posted["blobs"] == [b"one", b"two"] and posted["timeout"] == media.DEFAULT_PAIRED_VISION_TIMEOUT

    posted["body"] = {"success": False, "error": "Vision embedding model not available"}
    with pytest.raises(RuntimeError, match="not available"):
        media._post_parser_vision_batch([(b"one", "image/png")])
