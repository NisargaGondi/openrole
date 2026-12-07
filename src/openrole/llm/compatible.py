"""OpenAI-compatible chat backends: OpenAI, OpenRouter, Fireworks.

Latency notes (measured 2026-12-05 on Fireworks, 90-word email prompt):

    model                default thinking   reasoning_effort=low/none
    kimi-k3              11.6 s             2.7-3.8 s
    glm-5p3              16.6 s             1.8 s   (thinking-only: "none" rejected)
    deepseek-v4p1-flash   7.9 s             1.7 s

On large batched prompts the default (maximum) thinking ran to minutes per call,
which is most of why a single job pipeline took 15-40 minutes. Every model built
here therefore gets an explicit reasoning effort, a request timeout and bounded
retries.
"""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI

from openrole.config import get_settings

# Models that refuse reasoning_effort="none" (thinking cannot be disabled).
_THINKING_ONLY_MARKERS = ("glm-5",)


def clamp_effort_for_model(model_name: str, effort: str | None) -> str | None:
    """GLM 5.x is thinking-only on Fireworks: map "none" to "low"."""
    if effort != "none":
        return effort
    lowered = (model_name or "").lower()
    if any(marker in lowered for marker in _THINKING_ONLY_MARKERS):
        return "low"
    return effort


def _chat_openai_compatible(
    *,
    api_key: str,
    api_base: str | None,
    model_name: str,
    temperature: float,
    openrouter_headers: bool = False,
    reasoning_effort: str | None = None,
    max_tokens: int | None = None,
    timeout: float | None = None,
    send_reasoning_effort: bool = True,
) -> BaseChatModel:
    settings = get_settings()
    kwargs: dict = {
        "model": model_name,
        "api_key": api_key,
        "temperature": temperature,
        "timeout": timeout or settings.llm_request_timeout_s,
        "max_retries": max(0, int(settings.llm_max_retries)),
    }
    if max_tokens:
        kwargs["max_tokens"] = int(max_tokens)
    if api_base:
        kwargs["base_url"] = api_base.rstrip("/")

    extra_body: dict = {}
    if openrouter_headers:
        kwargs["default_headers"] = {
            "HTTP-Referer": "https://github.com/NisargaGondi/openrole",
            "X-Title": "OpenRole",
        }
        extra_body["reasoning"] = {"effort": reasoning_effort or "none"}
    elif send_reasoning_effort and reasoning_effort:
        extra_body["reasoning_effort"] = clamp_effort_for_model(model_name, reasoning_effort)
    if extra_body:
        kwargs["extra_body"] = extra_body
    return ChatOpenAI(**kwargs)


def get_openai_chat_model(
    *,
    writing: bool = False,
    ingestion: bool = False,
    research: bool = False,
    fast: bool = False,
    temperature: float = 0.2,
    reasoning_effort: str | None = None,
    max_tokens: int | None = None,
    timeout: float | None = None,
) -> BaseChatModel:
    settings = get_settings()
    if not settings.openai_api_key:
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Add it to .env before using OpenAI/OpenRouter."
        )
    if fast or ingestion:
        model_name = settings.openai_model_ingestion
    elif research:
        model_name = settings.openai_model_writing
    elif writing:
        model_name = settings.openai_model_writing
    else:
        model_name = settings.openai_model_default
    model_name = settings.resolve_openai_model(model_name)
    # Plain OpenAI chat models (gpt-4o family) reject reasoning_effort.
    is_reasoning_openai = model_name.startswith(("o1", "o3", "o4", "gpt-5"))
    return _chat_openai_compatible(
        api_key=settings.openai_api_key,
        api_base=settings.resolved_openai_api_base,
        model_name=model_name,
        temperature=temperature,
        openrouter_headers=settings.using_openrouter,
        reasoning_effort=reasoning_effort,
        max_tokens=max_tokens,
        timeout=timeout,
        send_reasoning_effort=is_reasoning_openai,
    )


def get_fireworks_chat_model(
    *,
    writing: bool = False,
    ingestion: bool = False,
    research: bool = False,
    fast: bool = False,
    temperature: float = 0.2,
    reasoning_effort: str | None = None,
    max_tokens: int | None = None,
    timeout: float | None = None,
) -> BaseChatModel:
    settings = get_settings()
    if not settings.fireworks_api_key:
        raise RuntimeError(
            "FIREWORKS_API_KEY is not set. Copy from SummerRA/SED/.env or add to openrole/.env."
        )
    if fast:
        model_name = settings.fireworks_model_fast
    elif ingestion:
        # JD parsing, people-finding context, fast extraction
        model_name = settings.fireworks_model_ingestion
    elif research:
        # Tavily/web synthesis, research agents, contact relevance
        model_name = settings.fireworks_model_research
    elif writing:
        # Outreach, resume, application drafts
        model_name = settings.fireworks_model_writing
    else:
        # Draft evaluation, general reasoning
        model_name = settings.fireworks_model_default
    model_name = settings.resolve_fireworks_model(model_name)
    return _chat_openai_compatible(
        api_key=settings.fireworks_api_key,
        api_base=settings.fireworks_api_base,
        model_name=model_name,
        temperature=temperature,
        reasoning_effort=reasoning_effort,
        max_tokens=max_tokens,
        timeout=timeout,
    )
