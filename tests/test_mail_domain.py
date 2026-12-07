"""Guessed emails go to a domain that actually receives mail."""

from __future__ import annotations

from openrole.tools import mail_domain as md

_MX = {"makenotion.com", "fal.ai", "wisdom.ai", "deepmind.com", "google.com", "cogent.security", "fal.com_no"}


def _fake_mx(domain):
    return domain in _MX


def test_website_with_mail_server_is_used(monkeypatch):
    monkeypatch.setattr(md, "has_mx", _fake_mx)
    assert md.resolve_mail_domain("Cogent Security", "cogent.security") == {
        "domain": "cogent.security", "source": "website",
    }


def test_known_real_addresses_beat_the_website(monkeypatch):
    monkeypatch.setattr(md, "has_mx", _fake_mx)
    out = md.resolve_mail_domain(
        "Notion", "notion.so", known_emails=["a@makenotion.com", "b@makenotion.com", "c@gmail.com"]
    )
    assert out == {"domain": "makenotion.com", "source": "known_contacts"}


def test_alternate_needs_mail_server_and_web_evidence(monkeypatch):
    monkeypatch.setattr(md, "has_mx", _fake_mx)
    seen = []

    def confirms(domain, company):
        seen.append(domain)
        return domain in {"makenotion.com", "fal.ai", "wisdom.ai", "deepmind.com"}

    monkeypatch.setattr(md, "_web_confirms", confirms)
    assert md.resolve_mail_domain("Notion", "notion.so")["domain"] == "makenotion.com"
    assert md.resolve_mail_domain("fal", "fal.com")["domain"] == "fal.ai"
    assert md.resolve_mail_domain("WisdomAI", "wisdomai.com")["domain"] == "wisdom.ai"
    assert md.resolve_mail_domain("Google DeepMind", "googledeepmind.com")["domain"] == "deepmind.com"
    # Only domains with a mail server are searched.
    assert all(_fake_mx(d) for d in seen)


def test_no_confirmed_domain_means_no_guessing(monkeypatch):
    monkeypatch.setattr(md, "has_mx", _fake_mx)
    monkeypatch.setattr(md, "_web_confirms", lambda d, c: False)
    assert md.resolve_mail_domain("SpaceXAI", "spacexai.com") is None


def test_dns_unavailable_keeps_website(monkeypatch):
    monkeypatch.setattr(md, "has_mx", lambda d: None)
    assert md.resolve_mail_domain("Acme", "acme.com")["domain"] == "acme.com"


def test_one_stray_address_does_not_move_a_working_domain(monkeypatch):
    monkeypatch.setattr(md, "has_mx", lambda d: d in {"noso.so", "nosolab.com"})
    out = md.resolve_mail_domain("NOSO LABS", "noso.so", known_emails=["team@nosolab.com"])
    assert out["domain"] == "noso.so"


def test_web_evidence_must_name_the_whole_company(monkeypatch):
    rows = [{"title": "Contact", "content": "reach jane@tiktok.ai for TikTok press", "url": "https://a.example"}]
    monkeypatch.setattr("openrole.tools.web_search.is_configured", lambda: True)
    monkeypatch.setattr("openrole.tools.web_search.search_web", lambda *a, **k: rows)
    assert not md._web_confirms("tiktok.ai", "TikTok USDS Joint Venture")
    rows[0]["content"] = "WisdomAI team: hello@wisdom.ai"
    assert md._web_confirms("wisdom.ai", "WisdomAI")

    rows[0] = {"title": "", "content": "SpaceXAI: no specific email for @spacex.ai", "url": ""}
    assert not md._web_confirms("spacex.ai", "SpaceXAI")
    rows[0] = {"title": "", "content": "SpaceXAI uses no email for @spacex.ai", "url": "https://b.example"}
    assert not md._web_confirms("spacex.ai", "SpaceXAI")
