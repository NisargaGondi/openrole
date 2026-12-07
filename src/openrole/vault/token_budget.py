"""Token/char budget allocator — drop lowest-scored hits first."""

from __future__ import annotations


def allocate_snippets(
    snippets: list[tuple[str, float]],
    *,
    char_budget: int,
) -> str:
    """Merge (text, score) pairs into one string within char_budget."""
    if not snippets or char_budget <= 0:
        return ""
    ranked = sorted(snippets, key=lambda x: x[1], reverse=True)
    parts: list[str] = []
    used = 0
    for text, _score in ranked:
        text = (text or "").strip()
        if not text:
            continue
        remaining = char_budget - used
        if remaining <= 100:
            break
        if len(text) > remaining:
            text = text[: max(0, remaining - 3)].rstrip() + "..."
        parts.append(text)
        used += len(text) + 2
        if used >= char_budget:
            break
    return "\n\n".join(parts)
