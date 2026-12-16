"""Tests for CareerShift auth and JSON parsing."""

from openrole.scrapers.careershift_auth import (
    CONTACTS_SEARCH_URL,
    _is_app_url,
    _is_login_url,
)
from openrole.scrapers.careershift_client import (
    _extract_contacts_from_json,
    _looks_like_contact,
    _looks_like_person_name,
    _normalize_contact_row,
    to_ranking_person,
)


def test_login_url_detected():
    assert _is_login_url("https://www.careershift.com/Account/Login")
    assert _is_login_url("https://app.careershift.com/login")
    assert _is_login_url("https://www.careershift.com/user/signup?group=CMU")


def test_app_url_new_host():
    assert _is_app_url("https://app.careershift.com/contacts/search")
    assert _is_app_url(CONTACTS_SEARCH_URL)


def test_app_url_legacy_host():
    assert _is_app_url("https://www.careershift.com/App/Contacts/Search")


def test_contacts_search_not_login():
    assert not _is_login_url("https://app.careershift.com/contacts/search")


def test_looks_like_contact():
    row = {"firstName": "Ada", "lastName": "Lovelace", "title": "Engineer", "email": "ada@co.com"}
    assert _looks_like_contact(row)


def test_extract_contacts_from_nested_json():
    payload = {
        "results": [
            {
                "contactId": "42",
                "firstName": "Ravi",
                "lastName": "Kumar",
                "title": "Engineering Manager",
                "email": "rkumar@cadence.com",
                "city": "San Jose",
                "state": "CA",
                "companyName": "Cadence",
            }
        ]
    }
    rows = _extract_contacts_from_json(payload)
    assert len(rows) == 1
    assert rows[0]["full_name"] == "Ravi Kumar"
    assert rows[0]["email"] == "rkumar@cadence.com"


def test_person_name_heuristic():
    assert _looks_like_person_name("Ismail Hussain")
    assert not _looks_like_person_name("Recommended contacts in Pennsylvania")
    assert not _looks_like_person_name("Search LinkedIn")


def test_normalize_api_contact():
    from openrole.scrapers.careershift_client import _normalize_api_contact

    row = _normalize_api_contact(
        {
            "externalId": "3246021627",
            "name": "Neil Robinson",
            "jobTitle": "Intel Tensilica IP Sales Executive",
            "companyName": "Cadence Design Systems",
            "hasEmail": True,
        }
    )
    assert row["full_name"] == "Neil Robinson"
    assert row["company"] == "Cadence Design Systems"
    assert row["has_email"] is True


def test_parse_result_card_text():
    from openrole.scrapers.careershift_client import _parse_result_card_text

    parsed = _parse_result_card_text(
        "Helen Bird\nCadence Design Systems | Director, Human Resources"
    )
    assert parsed["full_name"] == "Helen Bird"
    assert parsed["company"] == "Cadence Design Systems"
    assert "Director" in (parsed["title"] or "")


def test_scan_text_for_email_skips_placeholders():
    from openrole.scrapers.careershift_client import _scan_text_for_email

    assert _scan_text_for_email("Email\nmatthias@anthropic.com\nLocation") == "matthias@anthropic.com"
    assert _scan_text_for_email("email@example.com") is None


def test_scan_text_for_email_ignores_careershift_domain():
    from openrole.scrapers.careershift_client import _scan_text_for_email

    assert _scan_text_for_email("support@careershift.com\npat@anthropic.com") == "pat@anthropic.com"

    normalized = _normalize_contact_row(
        {
            "contactId": "99",
            "fullName": "Mark A",
            "title": "Technical Recruiter",
            "email": "mapton@cadence.com",
            "location": "San Jose, CA",
        }
    )
    person = to_ranking_person(normalized)
    assert person["id"] == "cs:99"
    assert person["_openrole_careershift"] is True
    assert person["has_email"] is True


def test_best_name_match_prefers_exact():
    from openrole.scrapers.careershift_client import _best_name_match, to_ranking_person

    rows = [
        to_ranking_person(
            {
                "full_name": "Jane Doe",
                "title": "Engineer",
                "email": "jane@co.com",
            }
        ),
        to_ranking_person(
            {
                "full_name": "John Smith",
                "title": "Recruiter",
                "email": "john@co.com",
            }
        ),
    ]
    match = _best_name_match(rows, "Jane Doe")
    assert match is not None
    assert match.get("first_name") == "Jane" or "Jane" in str(match)


def test_title_for_cs_search_strips_company_suffix():
    from openrole.scrapers.careershift_client import _title_for_cs_search

    assert _title_for_cs_search("Industrial Engineering Manager - Netflix", "Netflix") == (
        "Industrial Engineering Manager"
    )
    assert _title_for_cs_search("Engineer, ML", "Netflix") == "Engineer"


def test_fetch_contact_email_uses_name_field_not_title_keyword(monkeypatch):
    from unittest.mock import patch

    from openrole.scrapers.careershift_client import fetch_contact_email, to_ranking_person

    captured: list[dict] = []

    def _fake_batch(queries):
        captured.extend(queries)
        return [
            to_ranking_person(
                {
                    "full_name": "Sana Dorani",
                    "title": "Manager, Industrial Engineering",
                    "email": "sdorani@netflix.com",
                    "company": "Netflix",
                }
            )
        ]

    with patch("openrole.scrapers.careershift_client.is_ready", return_value=True):
        with patch(
            "openrole.scrapers.careershift_client.search_contacts_batch_email_fetch",
            side_effect=_fake_batch,
        ):
            result = fetch_contact_email(
                company_name="Netflix",
                full_name="Sana Dorani",
                title="Industrial Engineering Manager - Netflix",
            )

    assert result["ok"] is True
    assert result["email"] == "sdorani@netflix.com"
    assert len(captured) >= 1
    assert captured[0]["contact_name"] == "Sana Dorani"
    assert captured[0]["company_name"] == "Netflix"
    # Round 1 fills the company combobox so we do not match a same-name person elsewhere.
    assert captured[0].get("skip_company_combobox") is False
    assert captured[0].get("position_keywords") is None


def test_fetch_contact_email_hamidreza_name_only_search(monkeypatch):
    from unittest.mock import patch

    from openrole.scrapers.careershift_client import fetch_contact_email, to_ranking_person

    with patch("openrole.scrapers.careershift_client.is_ready", return_value=True):
        with patch(
            "openrole.scrapers.careershift_client.search_contacts_batch_email_fetch",
            return_value=[
                to_ranking_person(
                    {
                        "full_name": "Harlan Bede",
                        "title": "Manager, Machine Learning",
                        "email": "hbede@netflix.com",
                        "company": "Netflix",
                    }
                )
            ],
        ):
            result = fetch_contact_email(
                company_name="Netflix",
                full_name="Harlan Bede",
                title="ML/Causal Inference and Optimization at Netflix",
            )

    assert result["ok"] is True
    assert result["email"] == "hbede@netflix.com"


def test_pick_company_option_prefers_exact_openai():
    from openrole.scrapers.careershift_client import _pick_company_option_index

    options = [
        'Contains "OpenAI"',
        "Unlimited and Free AI Chatgpt openAI copywriter AI content Generator plugsky.com · United",
        "OpenAI openai.com · San Francisco, California · 5,000 employees",
        "The OpenAI Deployment deploy.co · San Francisco, California · 400 employees",
    ]
    assert _pick_company_option_index(options, "OpenAI") == 2


def test_pick_company_option_falls_back_to_contains():
    from openrole.scrapers.careershift_client import _pick_company_option_index

    options = ['Contains "OpenAI"']
    assert _pick_company_option_index(options, "OpenAI") == 0


def test_filter_rows_by_company():
    from openrole.scrapers.careershift_client import _filter_rows_by_company, to_ranking_person

    rows = [
        to_ranking_person({"full_name": "Owen Keller", "company": "OpenAI", "email": "i@openai.com"}),
        to_ranking_person({"full_name": "Owen Keller", "company": "StyleDrop", "email": None}),
    ]
    filtered = _filter_rows_by_company(rows, "OpenAI")
    assert len(filtered) == 1
    assert filtered[0]["company"] == "OpenAI"


def test_careershift_search_names_strips_parenthetical_nickname():
    from openrole.scrapers.careershift_client import _careershift_search_names

    names = _careershift_search_names("Theodoros (Theo) Pappas")
    assert names[0] == "Theodoros (Theo) Pappas"
    assert "Theodoros Pappas" in names


def test_best_name_match_parenthetical_nickname():
    from openrole.scrapers.careershift_client import _best_name_match, to_ranking_person

    rows = [
        to_ranking_person(
            {
                "full_name": "Theodoros Pappas",
                "title": "Agent Security Lead",
                "email": "f@openai.com",
                "company": "OpenAI",
            }
        )
    ]
    match = _best_name_match(rows, "Theodoros (Theo) Pappas", require_name_overlap=True)
    assert match is not None
    assert match["name"] == "Theodoros Pappas"


def test_detail_card_order_prefers_target_name():
    from openrole.scrapers.careershift_client import _detail_card_order

    cards = [
        {"full_name": "Charles Dunbar", "company": "HRS agency"},
        {"full_name": "Chad Dunbar", "company": "OpenAI"},
        {"full_name": "Charles Dunbar", "company": "Longview Power"},
    ]
    assert _detail_card_order(cards, prefer_name="Chad Dunbar", max_detail=1) == [1]
    assert _detail_card_order(cards, prefer_name="Chad Dunbar", max_detail=2)[0] == 1


def test_disambiguate_morgan_hale_google_over_wrong_company():
    from openrole.scrapers.careershift_client import _disambiguate_contact_rows, to_ranking_person

    rows = [
        to_ranking_person(
            {
                "full_name": "Morgan Hale",
                "company": "Fresh Direct Produce",
                "email": "morgan.hale@freshdirectproduce.com",
                "title": "Regional Sales Manager",
            }
        ),
        to_ranking_person(
            {
                "full_name": "Morgan Hale",
                "company": "Google",
                "email": None,
                "title": "Director, Machine Learning & AI Product Introduction",
            }
        ),
    ]
    match = _disambiguate_contact_rows(
        rows,
        full_name="Morgan Hale",
        company_name="Google",
        title="Director, Machine Learning & Ai Product Introduction at Google",
    )
    assert match is not None
    assert match["company"] == "Google"


def test_disambiguate_same_name_by_title_when_company_missing():
    from openrole.scrapers.careershift_client import _disambiguate_contact_rows, to_ranking_person

    rows = [
        to_ranking_person(
            {
                "full_name": "Morgan Hale",
                "company": "Fresh Direct Produce",
                "email": "morgan.hale@freshdirectproduce.com",
                "title": "Regional Sales Manager",
            }
        ),
        to_ranking_person(
            {
                "full_name": "Morgan Hale",
                "company": None,
                "email": None,
                "title": "Director, Machine Learning & AI Product Introduction",
            }
        ),
    ]
    match = _disambiguate_contact_rows(
        rows,
        full_name="Morgan Hale",
        company_name="Google",
        title="Director, Machine Learning & AI Product Introduction",
    )
    assert match is not None
    assert "Machine Learning" in (match.get("title") or "")


def test_fetch_contact_email_disambiguates_homonyms(monkeypatch):
    from unittest.mock import patch

    from openrole.scrapers.careershift_client import fetch_contact_email, to_ranking_person

    with patch("openrole.scrapers.careershift_client.is_ready", return_value=True):
        with patch(
            "openrole.scrapers.careershift_client.search_contacts_batch_email_fetch",
            return_value=[
                to_ranking_person(
                    {
                        "full_name": "Morgan Hale",
                        "company": "Fresh Direct Produce",
                        "email": "morgan.hale@freshdirectproduce.com",
                        "title": "Sales",
                    }
                ),
                to_ranking_person(
                    {
                        "full_name": "Morgan Hale",
                        "company": "Google",
                        "email": "mhale@google.com",
                        "title": "Director, Machine Learning & AI Product Introduction",
                    }
                ),
            ],
        ):
            result = fetch_contact_email(
                company_name="Google",
                full_name="Morgan Hale",
                title="Director, Machine Learning & Ai Product Introduction at Google",
            )

    assert result["ok"] is True
    assert result["email"] == "mhale@google.com"
    assert result["fields"]["organization_name"] == "Google"


def test_fetch_contact_email_rejects_wrong_company_then_retries(monkeypatch):
    """Stripe search must not keep an RLB email; fall through until Stripe email is found."""
    from unittest.mock import patch

    from openrole.scrapers.careershift_client import fetch_contact_email, to_ranking_person

    calls: list[dict] = []

    def _fake_batch(queries):
        calls.extend(queries)
        q = queries[0]
        # Full-name + company only finds the wrong employer.
        if q.get("contact_name") == "Avery Lin" and not q.get("skip_company_combobox"):
            return [
                to_ranking_person(
                    {
                        "full_name": "Avery Lin",
                        "company": "Rider Levett Bucknall",
                        "email": "avery.l.lin@cn.rlb.com",
                        "title": "Manager",
                    }
                )
            ]
        # First-name + company finds Stripe.
        return [
            to_ranking_person(
                {
                    "full_name": "Avery Lin",
                    "company": "Stripe",
                    "email": "averylin@stripe.com",
                    "title": "Engineering Manager",
                }
            )
        ]

    with patch("openrole.scrapers.careershift_client.is_ready", return_value=True):
        with patch(
            "openrole.scrapers.careershift_client.search_contacts_batch_email_fetch",
            side_effect=_fake_batch,
        ):
            result = fetch_contact_email(
                company_name="Stripe",
                full_name="Avery Lin",
                title="Engineering Manager at Stripe",
            )

    assert result["ok"] is True
    assert result["email"] == "averylin@stripe.com"
    assert any(not q.get("skip_company_combobox") for q in calls)
    # First-name + company round is attempted after full-name + company fails to accept.
    assert any(q.get("contact_name") == "Avery" for q in calls)


def test_fetch_contact_email_falls_back_to_name_only(monkeypatch):
    from unittest.mock import patch

    from openrole.scrapers.careershift_client import fetch_contact_email, to_ranking_person

    calls: list[dict] = []

    def _fake_batch(queries):
        calls.extend(queries)
        q = queries[0]
        # Company rounds return nothing; name-only finally finds the person.
        if q.get("skip_company_combobox"):
            return [
                to_ranking_person(
                    {
                        "full_name": "Avery Lin",
                        "company": "Stripe",
                        "email": "averylin@stripe.com",
                        "title": "Engineering Manager",
                    }
                )
            ]
        return []

    with patch("openrole.scrapers.careershift_client.is_ready", return_value=True):
        with patch(
            "openrole.scrapers.careershift_client.search_contacts_batch_email_fetch",
            side_effect=_fake_batch,
        ):
            result = fetch_contact_email(
                company_name="Stripe",
                full_name="Avery Lin",
                title="Engineering Manager",
            )

    assert result["ok"] is True
    assert result["email"] == "averylin@stripe.com"
    assert any(q.get("skip_company_combobox") for q in calls)


def test_email_domain_looks_like_company():
    from openrole.scrapers.careershift_client import _email_domain_looks_like_company

    assert _email_domain_looks_like_company("averylin@stripe.com", "Stripe")
    assert not _email_domain_looks_like_company("avery.l.lin@cn.rlb.com", "Stripe")


def test_prioritize_parsed_contacts_puts_openai_chad_first():
    from openrole.scrapers.careershift_client import _prioritize_parsed_contacts

    parsed = [
        {"full_name": "Charles Dunbar", "company": "HRS agency", "email": "charles@hrs.agency"},
        {"full_name": "Chad Dunbar", "company": "OpenAI", "email": None},
        {"full_name": "Charles Dunbar", "company": "Longview Power", "email": None},
    ]
    ordered = _prioritize_parsed_contacts(
        parsed,
        contact_name="Chad Dunbar",
        company_name="OpenAI",
    )
    assert ordered[0]["full_name"] == "Chad Dunbar"


def test_detail_card_order_prefers_company_for_same_name():
    from openrole.scrapers.careershift_client import _detail_card_order

    cards = [
        {
            "full_name": "Morgan Hale",
            "company": "Fresh Direct Produce",
            "title": "Sales Manager",
        },
        {
            "full_name": "Morgan Hale",
            "company": "Google",
            "title": "Director, Machine Learning & AI Product Introduction",
        },
    ]
    order = _detail_card_order(
        cards,
        prefer_name="Morgan Hale",
        prefer_company="Google",
        prefer_title="Director, Machine Learning & AI Product Introduction",
        max_detail=1,
    )
    assert order == [1]


def test_refresh_reads_the_address_without_clicking_reveal_again(monkeypatch):
    from openrole.scrapers import careershift_client as cs

    calls = []

    def search(queries):
        query = queries[0]
        calls.append((query.get("force_detail"), query.get("skip_detail"), query["diagnostic"]["search"]))
        row = {"name": "Ada Lovelace", "company": "DoorDash", "title": "Recruiter"}
        if query["diagnostic"]["search"] == "refresh":
            row["email"] = "ada@doordash.com"
        else:
            query["diagnostic"]["revealed"] = True
        return [cs.to_ranking_person(row)]

    monkeypatch.setattr(cs, "is_ready", lambda: True)
    monkeypatch.setattr(cs, "search_contacts_batch_email_fetch", search)
    result = cs.fetch_contact_email(full_name="Ada Lovelace", company_name="DoorDash")
    assert result["email"] == "ada@doordash.com"
    assert calls[1] == (False, True, "refresh")


def test_refresh_does_not_take_a_different_profile(monkeypatch):
    from openrole.scrapers import careershift_client as cs

    def search(queries):
        query = queries[0]
        if query["diagnostic"]["search"] == "refresh":
            return [cs.to_ranking_person({
                "id": "222", "name": "Ada Lovelace", "company": "DoorDash", "email": "other@doordash.com",
            })]
        query["diagnostic"]["revealed"] = True
        return [cs.to_ranking_person({"id": "111", "name": "Ada Lovelace", "company": "DoorDash"})]

    monkeypatch.setattr(cs, "is_ready", lambda: True)
    monkeypatch.setattr(cs, "search_contacts_batch_email_fetch", search)
    result = cs.fetch_contact_email(full_name="Ada Lovelace", company_name="DoorDash")
    assert result["ok"] is False
    assert "usable work email" in result["error"]


def test_accented_name_preserves_target_across_broader_rounds(monkeypatch):
    from openrole.scrapers import careershift_client as cs

    calls = []

    def search(queries):
        q = queries[0]
        calls.append(q)
        if q["contact_name"] == "chen":
            return [{"name": "Zoe Chen", "company": "Acme, Inc.", "email": "zoe@acme.com"}]
        return [{"name": "Zoe Lee", "company": "Acme", "email": "lee@acme.com"}]

    monkeypatch.setattr(cs, "is_ready", lambda: True)
    monkeypatch.setattr(cs, "search_contacts_batch_email_fetch", search)
    result = cs.fetch_contact_email(full_name="Zoë Chen", company_name="Acme")
    assert result["email"] == "zoe@acme.com"
    assert calls[0]["contact_name"] == "Zoe Chen"
    assert all(q["target_name"] == "Zoë Chen" for q in calls)


def test_targeted_lookup_rejects_ties_and_similar_employers():
    from openrole.scrapers.careershift_client import _verified_candidate

    row = {"full_name": "Jo Reed", "company": "Sim"}
    assert not _verified_candidate([dict(row, company="Simple")], "Jo Reed", "Sim", None)
    assert not _verified_candidate([row, row.copy()], "Jo Reed", "Sim", None)
    assert not _verified_candidate([row], "Jo Smith", "Sim", None)
    engineer = dict(row, title="Engineer")
    assert _verified_candidate([row, engineer], "Jo Reed", "Sim", "Engineer") == engineer


def test_targeted_reveal_keeps_card_index_and_rejects_stale_panel(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, Mock
    from openrole.scrapers import careershift_client as cs

    page = Mock()
    cards = page.locator.return_value
    cards.count = AsyncMock(return_value=12)
    cards.nth.return_value.click = AsyncMock()
    row = {"full_name": "Zoe Chen", "company": "Acme"}
    monkeypatch.setattr(cs, "_result_cards_parsed", AsyncMock(return_value=[{}] * 11 + [row]))
    monkeypatch.setattr(cs, "_reveal_contact_details", AsyncMock())
    panel = AsyncMock(return_value={"full_name": "Zoe Lee", "email": "lee@acme.com"})
    monkeypatch.setattr(cs, "_read_contact_detail_panel", panel)
    result = asyncio.run(cs._enrich_contacts_from_detail_panels(
        page, [row], targeted=True, prefer_name="Zoë Chen", prefer_company="Acme", max_detail=1,
    ))
    cards.nth.assert_called_once_with(11)
    assert not result[0].get("email")


def test_lookup_preview_and_mismatch_do_not_verify_existing_address(monkeypatch):
    from fastapi.testclient import TestClient
    from openrole.api.main import app
    from openrole.api.serialize import contact_to_dict
    from openrole.db.models import Company, Contact
    from openrole.db.session import init_db, session_scope
    from openrole.scrapers import careershift_client as cs

    init_db()
    with session_scope() as session:
        co = Company(name="Acme", domain="acme.com")
        person = Contact(company=co, full_name="Zoë Chen", email="old@acme.com", metadata_json={})
        session.add(person)
        session.flush()
        cid = person.id
    client = TestClient(app)
    url = f"/api/contacts/{cid}/careershift-email"
    monkeypatch.setattr(cs, "fetch_contact_email", lambda **kw: {"ok": True, "email": "zoe@acme.com"})
    assert client.post(url, json={"preview": True}).json()["domain_match"]
    with session_scope() as session:
        assert session.get(Contact, cid).email == "old@acme.com"
    monkeypatch.setattr(cs, "fetch_contact_email", lambda **kw: {"ok": True, "email": "zoe@other.org"})
    assert client.post(url, json={}).status_code == 422
    with session_scope() as session:
        row = contact_to_dict(session.get(Contact, cid))
        assert row["email"] == "old@acme.com"
        assert not row["careershift_email_fetched"] and not row["careershift_email"]
