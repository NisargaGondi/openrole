"""Tests for scout context preview (role set first)."""

from unittest.mock import patch

from openrole.tools.scout_context import scout_context_preview


@patch("openrole.tools.scout_context.load_candidate_profile")
def test_scout_context_uses_role_set_terms(mock_profile):
    mock_profile.return_value = {
        "resumes": [],
        "warnings": [],
    }

    preview = scout_context_preview(resume_label=None, fetch_links=False)

    assert preview["search_terms"]
    assert "scout_roles" in preview["profile_sources"]
    assert preview["resume_label"] is None
    assert any("machine learning" in t.lower() or "software" in t.lower() for t in preview["search_terms"])
    assert "Role set:" in (preview["focus_summary"] or "")
