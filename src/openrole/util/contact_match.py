"""Match contacts across discovery runs (same company, same person)."""

from __future__ import annotations

import re
from typing import Any


def linkedin_slug(url: str | None) -> str:
    if not url:
        return ""
    m = re.search(r"linkedin\.com/in/([^/?#]+)", url, re.I)
    return (m.group(1).strip("/") if m else "").lower()


def name_fingerprint(name: str) -> tuple[str, str]:
    parts = (name or "").strip().split()
    if not parts:
        return "", ""
    first = re.sub(r"[^a-zA-Z]", "", parts[0]).lower()
    last_raw = parts[-1] if len(parts) > 1 else ""
    last_prefix = re.sub(r"\*.*", "", last_raw)
    last_prefix = re.sub(r"[^a-zA-Z]", "", last_prefix).lower()[:3]
    return first, last_prefix


def contacts_are_same_person(left: Any, right: Any) -> bool:
    """True when two contacts likely represent the same person at one company."""
    meta_l = _meta(left)
    meta_r = _meta(right)
    ap_l = meta_l.get("apollo_person_id")
    ap_r = meta_r.get("apollo_person_id")
    if ap_l and ap_r and str(ap_l) == str(ap_r):
        return True

    cs_l = meta_l.get("careershift_contact_id")
    cs_r = meta_r.get("careershift_contact_id")
    if cs_l and cs_r and str(cs_l) == str(cs_r):
        return True

    slug_l = linkedin_slug(_linkedin(left))
    slug_r = linkedin_slug(_linkedin(right))
    if slug_l and slug_r and slug_l == slug_r:
        return True

    email_l = (_email(left) or "").strip().lower()
    email_r = (_email(right) or "").strip().lower()
    if email_l and email_r and email_l == email_r:
        return True

    fl, ll = name_fingerprint(_name(left))
    fr, lr = name_fingerprint(_name(right))
    if not fl or not fr or fl != fr:
        return False
    if not ll or not lr:
        return False
    return ll.startswith(lr) or lr.startswith(ll)


def _meta(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return dict(obj.get("metadata_json") or {})
    return dict(getattr(obj, "metadata_json", None) or {})


def _name(obj: Any) -> str:
    if isinstance(obj, dict):
        return str(obj.get("full_name") or obj.get("name") or "")
    return str(getattr(obj, "full_name", None) or getattr(obj, "name", None) or "")


def _linkedin(obj: Any) -> str | None:
    if isinstance(obj, dict):
        return obj.get("linkedin_url")
    return getattr(obj, "linkedin_url", None)


def _email(obj: Any) -> str | None:
    if isinstance(obj, dict):
        return obj.get("email")
    return getattr(obj, "email", None)
