"""Thin, provider-agnostic LLM wrapper used by query rewriting, reranking,
and answer generation. Reads provider/model/key from env vars so no
credentials are hard-coded:

  LLM_PROVIDER      "anthropic" (default), "openai", or "gemini"
  ANTHROPIC_API_KEY / ANTHROPIC_MODEL   (default model: claude-sonnet-4-5)
  OPENAI_API_KEY    / OPENAI_MODEL      (default model: gpt-4o-mini)
  GEMINI_API_KEY    / GEMINI_MODEL      (default model: gemini-3.6-flash,
                                         free-tier friendly on Google AI Studio)
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()


from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter
from labor_rag.settings import Settings

_request_settings = ContextVar("llm_settings", default=None)
_usage_log = ContextVar("llm_usage_log", default=None)
_MODELS_WITHOUT_THINKING: set[str] = set()
_MODELS_EXHAUSTED_TODAY: set[str] = set()

@contextmanager
def use_settings(settings):
    token = _request_settings.set(settings)
    try:
        yield
    finally:
        _request_settings.reset(token)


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


def _complete(config, system: str, user: str, max_tokens: int) -> tuple[str, dict]:
    """The provider call; returns (text, {"model", "prompt", "completion"})."""
    provider = config.LLM_PROVIDER

    if provider == "gemini":
        import time
        from google import genai
        from google.genai import types, errors

        api_key = config.GEMINI_API_KEY
        if not api_key:
            raise RuntimeError("Set GEMINI_API_KEY to use LLM_PROVIDER=gemini.")
        client = genai.Client(api_key=api_key)
        primary_model = config.GEMINI_MODEL
        ordered = [primary_model, *[m for m in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-lite-latest") if m != primary_model]]
        active = [m for m in ordered if m not in _MODELS_EXHAUSTED_TODAY] or [primary_model]
        candidates = [active[0], active[0], *active[1:]]

        def _call_one(m: str):
            gen_kwargs = {
                "system_instruction": system,
                "max_output_tokens": max_tokens,
            }
            if m not in _MODELS_WITHOUT_THINKING:
                gen_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
            try:
                return client.models.generate_content(
                    model=m,
                    contents=user,
                    config=types.GenerateContentConfig(**gen_kwargs),
                )
            except errors.ClientError as exc:
                if "thinking_config" in gen_kwargs and ("INVALID_ARGUMENT" in str(exc) or "invalid argument" in str(exc).lower()):
                    _MODELS_WITHOUT_THINKING.add(m)
                    gen_kwargs.pop("thinking_config", None)
                    return client.models.generate_content(
                        model=m,
                        contents=user,
                        config=types.GenerateContentConfig(**gen_kwargs),
                    )
                raise

        last_exc = None
        used_model = active[0]
        resp = None
        for idx, m in enumerate(candidates):
            if m in _MODELS_EXHAUSTED_TODAY and any(x not in _MODELS_EXHAUSTED_TODAY for x in candidates[idx:]):
                continue
            used_model = m
            try:
                resp = _call_one(m)
                break
            except errors.ServerError as exc:
                last_exc = exc
                if idx + 1 < len(candidates):
                    time.sleep(2.0 * (idx + 1))
            except errors.ClientError as exc:
                last_exc = exc
                msg = str(exc)
                if "429" in msg:
                    if "PerDay" in msg:
                        _MODELS_EXHAUSTED_TODAY.add(m)
                        if any(x not in _MODELS_EXHAUSTED_TODAY for x in candidates[idx + 1:]):
                            time.sleep(1.0)
                            continue
                    elif idx + 1 < len(candidates):
                        time.sleep(10.0)
                        continue
                raise
        if resp is None:
            raise last_exc
        meta = getattr(resp, "usage_metadata", None)
        return resp.text, {"model": used_model, "prompt": getattr(meta, "prompt_token_count", None),
                           "completion": getattr(meta, "candidates_token_count", None)}

    if provider == "anthropic":
        import anthropic

        api_key = config.ANTHROPIC_API_KEY
        if not api_key:
            raise RuntimeError(
                "Set ANTHROPIC_API_KEY (or LLM_PROVIDER=openai + OPENAI_API_KEY) "
                "to use the LLM-backed pipeline stages."
            )
        client = anthropic.Anthropic(api_key=api_key)
        model = config.ANTHROPIC_MODEL
        resp = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        usage = getattr(resp, "usage", None)
        return "".join(block.text for block in resp.content if block.type == "text"), {
            "model": model, "prompt": getattr(usage, "input_tokens", None),
            "completion": getattr(usage, "output_tokens", None)}

    if provider == "openai":
        from openai import OpenAI

        api_key = config.OPENAI_API_KEY
        if not api_key:
            raise RuntimeError("Set OPENAI_API_KEY to use LLM_PROVIDER=openai.")
        client = OpenAI(api_key=api_key)
        model = config.OPENAI_MODEL
        resp = client.chat.completions.create(
            model=model,
            max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
        usage = getattr(resp, "usage", None)
        return resp.choices[0].message.content, {
            "model": model, "prompt": getattr(usage, "prompt_tokens", None),
            "completion": getattr(usage, "completion_tokens", None)}

    raise ValueError(f"Unknown LLM_PROVIDER: {provider!r}")
