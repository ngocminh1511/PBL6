"""Reasoning levels map to provider parameters; no cloud calls."""
from types import SimpleNamespace

import pytest

from labor_rag.generation import llm_client
from labor_rag.generation.llm_client import EmptyCompletion, LLMClient, reasoning_request
from labor_rag.settings import Settings
from src.backend.app.services import configuration


@pytest.mark.parametrize("provider,model,level,expected", [
    ("groq", "openai/gpt-oss-20b", "off", {"reasoning_effort": "low"}),
    ("groq", "qwen/qwen3.8-27b", "off", {"reasoning_effort": "none"}),
    ("groq", "qwen/qwen3.8-27b", "high", {"reasoning_effort": "high"}),
    ("groq", "openai/gpt-oss-20b", "default", {}),
    ("gemini", "gemini-3.6-flash", "off", {"thinking_level": "MINIMAL"}),
    ("gemini", "gemini-3.6-flash", "default", {}),
    ("gemini", "gemini-2.5-flash", "default", {"thinking_budget": 0}),
    ("gemini", "gemini-2.5-pro", "off", {"thinking_budget": 128}),
    ("anthropic", "claude-haiku-5-5", "default", {}),
    ("anthropic", "claude-haiku-5-5", "medium", {"output_config": {"effort": "medium"}}),
    ("anthropic", "claude-haiku-5-5", "off", {"thinking": {"type": "disabled"}}),
    ("anthropic", "claude-sonnet-5-5", "off", {"thinking": {"type": "between_tools"}}),
    ("anthropic", "claude-opus-5-5", "off", {"output_config": {"effort": "low"}}),
])
def test_reasoning_levels_map_to_provider_parameters(provider, model, level, expected):
    assert reasoning_request(provider, model, level) == expected


def fake_client(config, responses):
    requests = []

    def create(**kwargs):
        requests.append(kwargs)
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=item[0]), finish_reason=item[1])],
                               usage=None)

    client = LLMClient(config)
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    return client, requests


def groq(**values):
    return Settings(_env_file=None, LLM_PROVIDER="groq", GROQ_MODEL="qwen/qwen3.8-27b", GROQ_API_KEY="k", **values)


def test_call_level_overrides_profile_and_adds_output_headroom():
    client, requests = fake_client(groq(LLM_REASONING="high"), [("<think>nháp</think>LEGAL", "stop"), ("Trả lời", "stop")])
    assert client.complete("system", "user", max_tokens=10, reasoning="off") == "LEGAL"
    assert client.complete("system", "user", max_tokens=1500) == "Trả lời"
    assert [r["reasoning_effort"] for r in requests] == ["none", "high"]
    assert [r["max_tokens"] for r in requests] == [10 + 256, 1500 + 4096]


def test_rejected_reasoning_parameter_falls_back_once():
    error = RuntimeError("unsupported")
    error.status_code = 400
    client, requests = fake_client(groq(LLM_REASONING="low"), [error, ("OK", "stop"), ("OK", "stop")])
    assert client.complete("s", "u") == "OK" and client.complete("s", "u") == "OK"
    assert ["reasoning_effort" in r for r in requests] == [True, False, False]


def test_other_errors_are_not_retried():
    error = RuntimeError("quota")
    error.status_code = 429
    client, requests = fake_client(groq(LLM_REASONING="low"), [error])
    with pytest.raises(RuntimeError):
        client.complete("s", "u")
    assert len(requests) == 1


def test_reasoning_that_uses_the_output_limit_has_a_specific_message():
    client, _ = fake_client(groq(), [("<think>chưa xong", "length")])
    with pytest.raises(EmptyCompletion) as caught:
        client.complete("s", "u")
    code, message = configuration.failure_message(caught.value)
    assert code == "output_limit" and "suy luận" in message


def test_provider_server_errors_are_reported_as_temporary():
    error = RuntimeError("private")
    error.code = 503
    code, message = configuration.failure_message(error)
    assert code == "provider_error" and "private" not in message


def fake_anthropic(config, text="Trả lời", stop="end_turn"):
    requests = []

    def create(**kwargs):
        requests.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
                               stop_reason=stop, usage=None)

    client = LLMClient(config)
    client._client = SimpleNamespace(messages=SimpleNamespace(create=create))
    return client, requests


def anthropic(**values):
    return Settings(_env_file=None, LLM_PROVIDER="anthropic", ANTHROPIC_MODEL="claude-haiku-5-5", ANTHROPIC_API_KEY="k", **values)


def test_anthropic_receives_reasoning_parameters_and_profile_answer_budget():
    client, requests = fake_anthropic(anthropic(LLM_REASONING="low", LLM_MAX_OUTPUT_TOKENS=5000))
    assert client.complete("s", "u") == "Trả lời"
    assert client.complete("s", "u", max_tokens=10, reasoning="off") == "Trả lời"
    assert requests[0]["output_config"] == {"effort": "low"} and requests[0]["max_tokens"] == 5000 + 1024
    assert requests[1]["thinking"] == {"type": "disabled"} and requests[1]["max_tokens"] == 10 + 256


def test_default_level_reserves_headroom_only_for_models_that_think_by_default():
    claude, claude_requests = fake_anthropic(anthropic())
    claude.complete("s", "u")
    assert "thinking" not in claude_requests[0] and claude_requests[0]["max_tokens"] == 4000 + 2048
    qwen, qwen_requests = fake_client(groq(), [("OK", "stop")])
    qwen.complete("s", "u")
    assert qwen_requests[0]["max_tokens"] == 4000


def test_module_complete_uses_the_scoped_answer_budget():
    config = anthropic(LLM_REASONING="off", LLM_MAX_OUTPUT_TOKENS=3000)
    client, requests = fake_anthropic(config)
    with llm_client.use_settings(config, client):
        llm_client.complete("s", "u")
    assert requests[0]["max_tokens"] == 3000 + 256
