from openrole.agents.employment_verify import (
    STATUS_CURRENT,
    STATUS_DEPARTED,
    STATUS_UNKNOWN,
    classify_employment_text,
    verify_contacts_still_employed,
)
from openrole.schemas.contact import ContactTier, DiscoveredContact


def test_former_title_is_departed():
    status, _ = classify_employment_text(
        company="Google",
        title="Former Security Engineer at Google",
        snippets=[],
    )
    assert status == STATUS_DEPARTED


def test_now_at_other_company_is_departed():
    status, reason = classify_employment_text(
        company="Google",
        title="Product Security Engineer",
        snippets=["Jane left Google and is now at Microsoft as a Staff Engineer."],
    )
    assert status == STATUS_DEPARTED
    assert "microsoft" in reason.lower() or "left" in reason.lower()


def test_current_title_at_target_company():
    status, _ = classify_employment_text(
        company="Google",
        title="Information Security Engineer at Google",
        snippets=[],
    )
    assert status == STATUS_CURRENT


def test_engineer_now_at_other_employer():
    status, _ = classify_employment_text(
        company="Google",
        title=None,
        snippets=["Priya Shah — Staff Software Engineer at Stripe"],
    )
    assert status == STATUS_DEPARTED


def test_unknown_without_signal():
    status, _ = classify_employment_text(
        company="Google",
        title="Alumni volunteer",
        snippets=["Carnegie Mellon University class of 2019"],
    )
    assert status == STATUS_UNKNOWN


def test_verify_drops_departed_but_keeps_unknown():
    departed = DiscoveredContact(
        full_name="Alex Left",
        title="Former Security Engineer at Google",
        tier=ContactTier.CMU_ALUMNI,
        is_cmu_alumni=True,
        metadata_json={"is_cmu_alumni": True},
    )
    unknown = DiscoveredContact(
        full_name="Sam Maybe",
        title="Alumni",
        tier=ContactTier.CMU_ALUMNI,
        is_cmu_alumni=True,
        metadata_json={"is_cmu_alumni": True},
    )
    contacts, warnings = verify_contacts_still_employed(
        [departed, unknown],
        company_name="Google",
        max_web_checks=0,
    )
    assert contacts[0].metadata_json["employment_status"] == STATUS_DEPARTED
    assert contacts[1].metadata_json["employment_status"] == STATUS_UNKNOWN
    assert any("Dropped 1" in w for w in warnings)
