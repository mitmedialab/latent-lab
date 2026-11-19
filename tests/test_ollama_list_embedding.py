"""The Ollama client embeds a LIST of texts through `/api/embed`.

`/api/embeddings` takes one string `prompt`; the v2 embed step
(`shared.ingest.steps._embed_texts`) hands every provider a list, which
Ollama answered with a 400 ("cannot unmarshal array into ... prompt of type
string") and every embed job of a locally-embedded v2 dataset failed.
"""

import pytest

from shared.ai_client.providers import ollama_provider
from shared.ai_client.providers.ollama_provider import OllamaProvider


class _Reply:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.test:11434")
    return OllamaProvider()


def _record(monkeypatch, answer):
    calls = []

    def post(url, json=None, headers=None, timeout=None):
        calls.append((url, json))
        return answer(url, json)

    monkeypatch.setattr(ollama_provider.requests, "post", post)
    return calls


def test_a_list_goes_to_the_batch_endpoint_in_one_request(client, monkeypatch):
    calls = _record(
        monkeypatch,
        lambda url, body: _Reply(200, {"embeddings": [[float(i)] for i, _ in enumerate(body["input"])]}),
    )
    vectors = client.embedding(input=["a", "b", "c"], model="nomic-embed-text")
    assert vectors == [[0.0], [1.0], [2.0]]
    assert len(calls) == 1
    url, body = calls[0]
    assert url.endswith("/api/embed")
    assert body == {"model": "nomic-embed-text", "input": ["a", "b", "c"]}


def test_a_single_string_keeps_the_single_endpoint_and_a_flat_vector(client, monkeypatch):
    calls = _record(monkeypatch, lambda url, body: _Reply(200, {"embedding": [1.0, 2.0]}))
    assert client.embedding(input="a", model="m") == [1.0, 2.0]
    assert calls[0][0].endswith("/api/embeddings")
    assert calls[0][1]["prompt"] == "a"


def test_an_empty_list_calls_nothing(client, monkeypatch):
    calls = _record(monkeypatch, lambda url, body: _Reply(500, "unreachable"))
    assert client.embedding(input=[], model="m") == []
    assert calls == []


def test_a_server_without_the_batch_endpoint_falls_back_to_one_call_per_text(client, monkeypatch):
    def answer(url, body):
        if url.endswith("/api/embed"):
            return _Reply(404, "404 page not found")
        return _Reply(200, {"embedding": [float(len(body["prompt"]))]})

    calls = _record(monkeypatch, answer)
    assert client.embedding(input=["a", "bb"], model="m") == [[1.0], [2.0]]
    assert [u.rsplit("/", 1)[1] for u, _ in calls] == ["embed", "embeddings", "embeddings"]


def test_a_missing_model_is_an_error_not_a_fallback(client, monkeypatch):
    _record(monkeypatch, lambda url, body: _Reply(404, '{"error":"model \\"m\\" not found, try pulling it first"}'))
    with pytest.raises(Exception, match="not found"):
        client.embedding(input=["a"], model="m")


def test_a_batch_over_the_context_length_is_split(client, monkeypatch):
    def answer(url, body):
        if len(body["input"]) > 1:
            return _Reply(400, '{"error":"input exceeds maximum context length"}')
        return _Reply(200, {"embeddings": [[float(len(body["input"][0]))]]})

    _record(monkeypatch, answer)
    assert client.embedding(input=["a", "bb", "ccc"], model="m") == [[1.0], [2.0], [3.0]]


def test_a_short_answer_is_refused(client, monkeypatch):
    _record(monkeypatch, lambda url, body: _Reply(200, {"embeddings": [[1.0]]}))
    with pytest.raises(Exception, match="1 embeddings for 2 inputs"):
        client.embedding(input=["a", "b"], model="m")


def test_one_text_over_the_context_length_is_embedded_by_its_head(client, monkeypatch):
    """Token-dense text (URLs, encoded data) overruns the context inside the
    chunk budget and Ollama's own truncation does not rescue it; one such
    message used to fail its embed job and, through the DAG, the dataset."""
    seen = []

    def answer(url, body):
        text = body["input"][0]
        seen.append(len(text))
        if len(text) > 1000:
            return _Reply(400, '{"error":"the input length exceeds the context length"}')
        return _Reply(200, {"embeddings": [[float(len(text))]]})

    _record(monkeypatch, answer)
    vectors = client.embedding(input=["x" * 5000], model="m")
    assert seen == [5000, 3000, 1800, 1080, 648]
    assert vectors == [[648.0]]


def test_a_short_text_refused_for_context_is_still_an_error(client, monkeypatch):
    _record(monkeypatch, lambda url, body: _Reply(400, '{"error":"the input length exceeds the context length"}'))
    with pytest.raises(Exception, match="context length"):
        client.embedding(input=["short"], model="m")


def test_a_long_text_inside_a_batch_does_not_fail_its_neighbours(client, monkeypatch):
    def answer(url, body):
        if any(len(t) > 1000 for t in body["input"]):
            return _Reply(400, '{"error":"the input length exceeds the context length"}')
        return _Reply(200, {"embeddings": [[float(len(t))] for t in body["input"]]})

    _record(monkeypatch, answer)
    assert client.embedding(input=["a", "x" * 2000, "bb"], model="m") == [[1.0], [720.0], [2.0]]
