"""Gmail helpers for follow-up drafts — human send only.

Compose URLs open Gmail with subject/body prefilled. OpenRole never sends mail.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote


def gmail_compose_url(*, to: str = "", subject: str = "", body: str = "") -> str:
    """Build a Gmail web compose URL (no auth; you press Send yourself)."""
    params = [
        "view=cm",
        "fs=1",
        f"to={quote(to or '')}",
        f"su={quote(subject or '')}",
        f"body={quote(body or '')}",
    ]
    return "https://mail.google.com/mail/?" + "&".join(params)


def gmail_send_status() -> dict[str, Any]:
    return {
        "send_enabled": False,
        "can_send": False,
        "compose_always_available": True,
        "mode": "manual_compose_only",
        "hint": "Open compose_url in the browser and press Send yourself — OpenRole never sends email.",
    }
