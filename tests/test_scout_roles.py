"""Tests for scout_roles.yml loader and title gates."""


from openrole.tools.scout_roles import (
    ScoutRolesConfig,
    load_scout_roles,
    title_matches_role_set,
)


def test_load_default_scout_roles():
    roles = load_scout_roles(force_reload=True)
    assert len(roles.search_terms) >= 15  # level-qualified terms (fit-model rewrite)
    assert "AI security engineer" in roles.search_terms
    assert not any(t in roles.search_terms for t in ("site reliability engineer", "quantitative developer"))
    assert any("machine learning" in t.lower() for t in roles.search_terms)
    assert any("security" in t.lower() for t in roles.search_terms)
    assert any("new grad" in t.lower() for t in roles.search_terms)
    assert roles.title_positive
    assert roles.title_negative
    ok, _ = title_matches_role_set("Member of Technical Staff", roles)
    assert ok
    ok, _ = title_matches_role_set("Forward Deployed Engineer", roles)
    assert ok
    bad, kind = title_matches_role_set("Software Engineer Intern", roles)
    assert not bad and kind == "negative"
    ok, _ = title_matches_role_set("Internal Tools Software Engineer", roles)
    assert ok


def test_title_matches_role_set_positive(tmp_path, monkeypatch):
    path = tmp_path / "roles.yml"
    path.write_text(
        "search_terms:\n  - software engineer\ntitle_positive:\n  - software engineer\n"
        "title_negative:\n  - sales\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SCOUT_ROLES_PATH", str(path))
    from openrole.config import clear_settings_cache

    clear_settings_cache()
    load_scout_roles.cache_clear() if hasattr(load_scout_roles, "cache_clear") else None
    from openrole.tools import scout_roles as mod

    mod._load_scout_roles_cached.cache_clear()
    roles = load_scout_roles(force_reload=True)
    ok, kind = title_matches_role_set("Senior Software Engineer", roles)
    assert ok and kind is None
    bad, kind2 = title_matches_role_set("Enterprise Sales Manager", roles)
    assert not bad and kind2 == "negative"
    miss, kind3 = title_matches_role_set("Product Designer", roles)
    assert not miss and kind3 == "positive"


def test_scout_roles_config_focus_summary():
    cfg = ScoutRolesConfig(search_terms=("a", "b", "c", "d", "e"))
    assert "Role set:" in cfg.focus_summary()
    assert "+1 more" in cfg.focus_summary()
