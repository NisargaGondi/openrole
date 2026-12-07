"""Select people contacts by tier quotas for outreach diversity.

Target mix (may overlap — a CMU alum who is also an engineer counts for both):
- 4 team engineers
- 3 executives (CEO / president / VP / Head of)
- 3 managers + HR / recruiters (at least 1 recruiter when one was found)
- 3 CMU alumni among the list (backfill dedicated alumni if needed)

Re-runs pin previously saved contacts into their buckets so the set does not
reshuffle every time Tavily/Apollo/LLM scores change.
"""

from __future__ import annotations

from openrole.agents.outreach_prompts import infer_tier_from_title
from openrole.schemas.contact import ContactTier, DiscoveredContact

TIER_QUOTAS: dict[ContactTier, int] = {
    ContactTier.TEAM_ENGINEER: 4,
    ContactTier.EXECUTIVE: 3,
    ContactTier.HIRING_MANAGER: 3,
}

CMU_ALUMNI_TARGET = 3
MIN_RECRUITERS = 1
MIN_CONTACTS = 10
MAX_CONTACTS = 13

_PRIMARY_TIERS = (
    ContactTier.EXECUTIVE,
    ContactTier.HIRING_MANAGER,
    ContactTier.TEAM_ENGINEER,
)

_MANAGER_HR_TIERS = frozenset(
    {
        ContactTier.HIRING_MANAGER,
        ContactTier.ROLE_RECRUITER,
        ContactTier.GENERAL_RECRUITER,
    }
)


def contact_identity(contact: DiscoveredContact) -> str:
    url = (contact.linkedin_url or "").strip().rstrip("/").lower()
    if url:
        return f"li:{url}"
    email = (contact.email or "").strip().lower()
    if email:
        return f"em:{email}"
    return f"nm:{(contact.full_name or '').strip().lower()}"


def is_departed(contact: DiscoveredContact) -> bool:
    """Not someone to contact for this company: left, or never shown to work there."""
    from openrole.agents.employment_verify import EXCLUDED_EMPLOYMENT

    return str((contact.metadata_json or {}).get("employment_status") or "") in EXCLUDED_EMPLOYMENT


def is_alumni(contact: DiscoveredContact) -> bool:
    if contact.is_cmu_alumni:
        return True
    meta = contact.metadata_json or {}
    if meta.get("is_cmu_alumni"):
        return True
    return contact.tier == ContactTier.CMU_ALUMNI


def normalize_contact_tiers(contacts: list[DiscoveredContact]) -> list[DiscoveredContact]:
    """Re-classify OTHER contacts when title clearly maps to engineer/manager/exec."""
    for contact in contacts:
        if contact.tier != ContactTier.OTHER or not contact.title:
            continue
        inferred = infer_tier_from_title(contact.title)
        if inferred != ContactTier.OTHER:
            contact.tier = inferred
    return contacts


def tier_quota_counts(contacts: list[DiscoveredContact]) -> dict[str, int]:
    counts = {tier.name: 0 for tier in TIER_QUOTAS}
    counts["CMU_ALUMNI"] = 0
    counts["MANAGER_HR"] = 0
    for contact in contacts:
        if is_departed(contact):
            continue
        if contact.tier in TIER_QUOTAS:
            counts[contact.tier.name] += 1
        if contact.tier in _MANAGER_HR_TIERS:
            counts["MANAGER_HR"] += 1
        if is_alumni(contact):
            counts["CMU_ALUMNI"] += 1
    return counts


def _sort_key(contact: DiscoveredContact) -> tuple:
    return (-int(contact.relevance_score or 0), (contact.full_name or "").lower())


def select_contacts_by_quota(
    contacts: list[DiscoveredContact],
    *,
    pinned: list[DiscoveredContact] | None = None,
    min_total: int = MIN_CONTACTS,
    max_total: int = MAX_CONTACTS,
) -> list[DiscoveredContact]:
    """Build a balanced outreach list: engineers, leaders, managers/HR, CMU alumni."""
    if not contacts:
        return []

    live = [c for c in contacts if not is_departed(c)]
    live = normalize_contact_tiers(live)
    by_id: dict[str, DiscoveredContact] = {}
    for contact in live:
        by_id[contact_identity(contact)] = contact

    pinned_list: list[DiscoveredContact] = []
    pinned_ids: set[str] = set()
    for contact in pinned or []:
        if is_departed(contact):
            continue
        key = contact_identity(contact)
        pinned_ids.add(key)
        if key not in by_id:
            by_id[key] = contact
        else:
            by_id[key].metadata_json["pinned_from_prior_run"] = True
        pinned_list.append(by_id[key])

    pool = sorted(by_id.values(), key=_sort_key)
    selected: list[DiscoveredContact] = []
    used: set[str] = set()

    def _append(contact: DiscoveredContact) -> bool:
        key = contact_identity(contact)
        if not key or key in used:
            return False
        selected.append(contact)
        used.add(key)
        return True

    def _take(predicate, limit: int) -> None:
        if limit <= 0:
            return
        taken = 0
        for contact in pinned_list:
            if taken >= limit:
                return
            if predicate(contact) and _append(contact):
                taken += 1
        for contact in pool:
            if taken >= limit:
                return
            if predicate(contact) and _append(contact):
                taken += 1

    _take(lambda c: c.tier == ContactTier.EXECUTIVE, TIER_QUOTAS[ContactTier.EXECUTIVE])
    _take(
        lambda c: c.tier == ContactTier.HIRING_MANAGER,
        TIER_QUOTAS[ContactTier.HIRING_MANAGER],
    )
    mgr_have = sum(1 for c in selected if c.tier in _MANAGER_HR_TIERS)
    # At least one recruiter when discovery found any: the only recruiter for a
    # role answered (1 of 4) while team engineers did not (0 of 66).
    _take(
        lambda c: c.tier in (ContactTier.ROLE_RECRUITER, ContactTier.GENERAL_RECRUITER),
        max(MIN_RECRUITERS, TIER_QUOTAS[ContactTier.HIRING_MANAGER] - mgr_have),
    )
    _take(lambda c: c.tier == ContactTier.TEAM_ENGINEER, TIER_QUOTAS[ContactTier.TEAM_ENGINEER])

    alumni_count = sum(1 for c in selected if is_alumni(c))
    if alumni_count < CMU_ALUMNI_TARGET:
        _take(is_alumni, CMU_ALUMNI_TARGET - alumni_count)

    if len(selected) < min_total:
        for contact in pinned_list + pool:
            if len(selected) >= min_total:
                break
            _append(contact)

    return selected[:max_total]
