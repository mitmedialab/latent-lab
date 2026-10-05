"""AnthropicClient._build_tool_request contract: prompt-cache marker on
the re-sent transcript, no mutation of the caller's messages, and the
tools/tool_choice shape the agent loop relies on. Pure request-building —
no API key, no network."""

import importlib
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("DB_LOCAL", "true")

_modules_before = set(sys.modules)
from shared.ai_client.tools import ToolSpec  # noqa: E402

_mod = importlib.import_module("shared.ai_client.providers.anthropic_provider")
ProviderClass = next(
    c for c in vars(_mod).values()
    if isinstance(c, type) and hasattr(c, "_build_tool_request")
)
SPEC = ToolSpec(name="fetch_url", description="fetch", input_schema={"type": "object"})

# Leave sys.modules as this module found it for the shared.ai_client tree.
# Several later-collected test modules stub that tree at import time,
# guarded by "not already loaded"; a real package left behind here would
# make those stubs silently skip and their tests run against real
# providers (EMBEDDING_MODEL errors). The objects imported above stay
# bound; later modules that need the real package re-import it.
for _name in [
    n for n in list(sys.modules)
    if n not in _modules_before and (n == "shared.ai_client" or n.startswith("shared.ai_client."))
]:
    del sys.modules[_name]
del _modules_before


def _provider():
    return ProviderClass(api_key="test-key")


def test_last_user_string_message_gets_a_cache_marker_without_mutating_input():
    messages = [{"role": "user", "content": "find patents"}]
    request = _provider()._build_tool_request("m", messages, [SPEC], system="SYS")

    assert request["messages"][-1]["content"] == [
        {"type": "text", "text": "find patents", "cache_control": {"type": "ephemeral"}}
    ]
    # The caller's transcript is untouched (markers must not accumulate).
    assert messages == [{"role": "user", "content": "find patents"}]
    assert request["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_last_tool_result_block_gets_the_marker_and_earlier_blocks_do_not():
    tool_result = {
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "a", "content": "page A"},
            {"type": "tool_result", "tool_use_id": "b", "content": "page B"},
        ],
    }
    messages = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "fetch_url", "input": {}}]},
        tool_result,
    ]
    request = _provider()._build_tool_request("m", messages, [SPEC], system=None)

    blocks = request["messages"][-1]["content"]
    assert "cache_control" not in blocks[0]
    assert blocks[1]["cache_control"] == {"type": "ephemeral"}
    # Earlier messages are passed through verbatim (same objects).
    assert request["messages"][0] is messages[0]
    assert request["messages"][1] is messages[1]
    assert "cache_control" not in tool_result["content"][1]
    assert "system" not in request


def test_empty_tools_omits_the_tools_key_and_tool_choice_passes_through():
    request = _provider()._build_tool_request(
        "m", [{"role": "user", "content": "x"}], [], system="S",
        tool_choice={"type": "none"}, max_tokens=123,
    )
    # This is why the agent loop's wrap-up keeps the tool specs attached:
    # with no tools key, a transcript holding tool blocks is rejected.
    assert "tools" not in request
    assert request["tool_choice"] == {"type": "none"}
    assert request["max_tokens"] == 123
