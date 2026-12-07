"""Route LLM calls to Vertex AI, Fireworks, OpenRouter, or OpenAI."""

from langchain_core.language_models import BaseChatModel

from openrole.config import get_settings


def _role_key(*, writing: bool, ingestion: bool, research: bool, fast: bool) -> str:
    # Same precedence the Fireworks/OpenAI builders use to pick the model.
    if fast:
        return "fast"
    if ingestion:
        return "ingestion"
    if research:
        return "research"
    if writing:
        return "writing"
    return "default"


def get_chat_model(
    *,
    writing: bool = False,
    ingestion: bool = False,
    research: bool = False,
    fast: bool = False,
    temperature: float = 0.2,
    reasoning: str | None = None,
    max_tokens: int | None = None,
    timeout: float | None = None,
) -> BaseChatModel:
    """Return a chat model for the active LLM_PROVIDER (or auto-detected fallback).

    ``reasoning`` overrides the per-role default effort (LLM_REASONING_*):
    ``none`` | ``low`` | ``medium`` | ``high``. ``max_tokens`` caps output length
    (and therefore latency) for calls that only need short answers.
    """
    settings = get_settings()
    provider = settings.resolved_llm_provider
    role = _role_key(writing=writing, ingestion=ingestion, research=research, fast=fast)
    effort = (reasoning or "").strip().lower() or settings.reasoning_effort_for(role)

    from openrole.llm.tracking import wrap_tracked

    if provider == "vertex":
        from openrole.llm.vertex import get_chat_model as get_vertex_chat_model

        inner = get_vertex_chat_model(
            writing=writing,
            ingestion=ingestion,
            research=research,
            fast=fast,
            temperature=temperature,
        )
    elif provider == "fireworks":
        from openrole.llm.compatible import get_fireworks_chat_model

        inner = get_fireworks_chat_model(
            writing=writing,
            ingestion=ingestion,
            research=research,
            fast=fast,
            temperature=temperature,
            reasoning_effort=effort,
            max_tokens=max_tokens,
            timeout=timeout,
        )
    elif provider in ("openrouter", "openai"):
        from openrole.llm.compatible import get_openai_chat_model

        inner = get_openai_chat_model(
            writing=writing,
            ingestion=ingestion,
            research=research,
            fast=fast,
            temperature=temperature,
            reasoning_effort=effort,
            max_tokens=max_tokens,
            timeout=timeout,
        )
    else:
        raise RuntimeError(settings.llm_configuration_hint())

    return wrap_tracked(
        inner,
        writing=writing,
        ingestion=ingestion,
        research=research,
        fast=fast,
        reasoning=effort,
    )
