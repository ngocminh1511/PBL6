"""Scoped LLM clients shared by rewrite, rerank, generation and the CLI."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter

from labor_rag.llm_providers import base_url_field, model_field, secret_field
from labor_rag.settings import Settings

_request_settings = ContextVar("llm_settings", default=None)
_request_client = ContextVar("llm_client", default=None)
_usage_log = ContextVar("llm_usage_log", default=None)


class LLMClient:
    """An application-owned resource. Construction does not open a connection."""

    def __init__(self, settings, *, timeout=60):
        self.settings = settings
        self.timeout = timeout
        self._client = None

    @property
    def model(self):
        provider = self.settings.LLM_PROVIDER
        return getattr(self.settings, model_field(provider).upper())

    def client(self):
        if self._client is not None:
            return self._client
        config = self.settings
        provider = config.LLM_PROVIDER
        key = getattr(config, secret_field(provider).upper())
        if provider != "local" and not key:
            raise ValueError("Chưa thiết lập API key cho LLM đã chọn.")
        if provider == "gemini":
            from google import genai
            self._client = genai.Client(api_key=key, http_options={
                "timeout": self.timeout * 1000, "retry_options": {"attempts": 1},
            })
        elif provider == "anthropic":
            from anthropic import Anthropic
            self._client = Anthropic(api_key=key, timeout=self.timeout, max_retries=0)
        else:
            from openai import OpenAI
            options = {"api_key": key or "local-no-auth", "timeout": self.timeout, "max_retries": 0}
            endpoint_field = base_url_field(provider)
            if endpoint_field:
                endpoint = getattr(config, endpoint_field.upper()).strip()
                if not endpoint:
                    raise ValueError("Chưa thiết lập địa chỉ API cho nhà cung cấp đã chọn.")
                options["base_url"] = endpoint
            self._client = OpenAI(**options)
        return self._client

    def complete_with_usage(self, system, user, max_tokens=1024):
        if not self.model.strip():
            raise ValueError("Chưa chọn model LLM.")
        client = self.client()
        provider = self.settings.LLM_PROVIDER
        if provider == "gemini":
            from google.genai import types
            options = {"system_instruction": system, "max_output_tokens": max_tokens}
            if "2.5-flash" in self.model:
                options["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
            response = client.models.generate_content(
                model=self.model, contents=user, config=types.GenerateContentConfig(**options))
            result = response.text
            meta = getattr(response, "usage_metadata", None)
            usage = {
                "model": self.model,
                "prompt": getattr(meta, "prompt_token_count", None),
                "completion": getattr(meta, "candidates_token_count", None),
            }
        elif provider == "anthropic":
            response = client.messages.create(model=self.model, max_tokens=max_tokens,
                system=system, messages=[{"role": "user", "content": user}])
            result = "".join(block.text for block in response.content if block.type == "text")
            meta = getattr(response, "usage", None)
            usage = {
                "model": self.model,
                "prompt": getattr(meta, "input_tokens", None),
                "completion": getattr(meta, "output_tokens", None),
            }
        else:
            response = client.chat.completions.create(model=self.model, max_tokens=max_tokens,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
            result = response.choices[0].message.content
            meta = getattr(response, "usage", None)
            usage = {
                "model": self.model,
                "prompt": getattr(meta, "prompt_tokens", None),
                "completion": getattr(meta, "completion_tokens", None),
            }
        if not result or not result.strip():
            raise RuntimeError("LLM chưa trả về nội dung văn bản.")
        return result, usage

    def complete(self, system, user, max_tokens=1024):
        result, _ = self.complete_with_usage(system, user, max_tokens=max_tokens)
        return result

    def models(self):
        client = self.client()
        if self.settings.LLM_PROVIDER == "gemini":
            return sorted({m.name.removeprefix("models/") for m in client.models.list()
                if m.name and "generateContent" in (m.supported_actions or [])})
        return sorted({m.id for m in client.models.list() if m.id})

    def close(self):
        if self._client is not None:
            self._client.close()
            self._client = None


@contextmanager
def use_settings(settings, client=None):
    owned = client is None
    client = client or LLMClient(settings)
    settings_token = _request_settings.set(settings)
    client_token = _request_client.set(client)
    try:
        yield
    finally:
        _request_client.reset(client_token)
        _request_settings.reset(settings_token)
        if owned:
            client.close()


@contextmanager
def record_usage():
    """Collect one entry per `complete()` call made in this thread while active.

    Entry: provider, model, seconds, prompt_tokens, completion_tokens (None when the provider
    reports no usage) and, for a failed call, error_type / error. Off unless used: callers that
    do not open it pay nothing and see no change."""
    calls: list[dict] = []
    token = _usage_log.set(calls)
    try:
        yield calls
    finally:
        _usage_log.reset(token)


def _complete(config, system: str, user: str, max_tokens: int) -> tuple[str, dict]:
    """The provider call; returns (text, {"model", "prompt", "completion"})."""
    client = _request_client.get()
    if client is not None and client.settings is config:
        return client.complete_with_usage(system, user, max_tokens=max_tokens)
    client = LLMClient(config)
    try:
        return client.complete_with_usage(system, user, max_tokens=max_tokens)
    finally:
        client.close()


def complete(system: str, user: str, max_tokens: int = 1024) -> str:
    config = _request_settings.get() or Settings()
    log = _usage_log.get()
    started = perf_counter()
    try:
        text, usage = _complete(config, system, user, max_tokens)
    except Exception as exc:
        if log is not None:
            log.append({"provider": config.LLM_PROVIDER, "seconds": round(perf_counter() - started, 3),
                        "error_type": type(exc).__name__, "error": str(exc)[:300]})
        raise
    if log is not None:
        log.append({"provider": config.LLM_PROVIDER, "model": usage["model"],
                    "seconds": round(perf_counter() - started, 3),
                    "prompt_tokens": usage["prompt"], "completion_tokens": usage["completion"]})
    return text
