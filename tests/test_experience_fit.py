"""Tests for experience requirement parsing."""

from openrole.agents.experience_fit import (
    experience_fit,
    parse_required_experience_years,
    title_experience_floor,
)


def test_principal_title_floor():
    assert title_experience_floor("Principal Software Engineer") == 6


def test_parse_jd_years():
    text = "6+ years of professional experience. 8+ years in compiler engineering."
    assert parse_required_experience_years(text, "Software Engineer") == 8


def test_compound_experience_requirement_without_senior_title():
    text = "7+ years of full-time software engineering experience and strong TypeScript skills."
    fits, required, _ = experience_fit(
        job_text=text, title="Software Engineer", candidate_years=2.0,
    )
    assert required == 7
    assert not fits


def test_experience_mismatch_for_student():
    fits, required, candidate = experience_fit(
        job_text="8+ years of experience in ML systems.",
        title="Principal Software Engineer",
        candidate_years=2.0,
        slack_years=1.0,
    )
    assert required == 8
    assert candidate == 2.0
    assert not fits


def test_ranges_use_minimum_and_preferred_sections_are_excluded():
    posting = """<h2>What you'll do</h2><p>Own reliability.</p>
    <h2>What You'll Bring</h2><ul>
    <li>3–11 years of full-stack, infrastructure engineering, or applied ML experience</li>
    <li>2+ years of experience in trust &amp; safety; consumer social experience preferred</li>
    </ul><h2>Nice to Haves</h2><p>7+ years of professional experience</p>"""
    from openrole.agents.experience_fit import experience_requirements

    assert [n for n, _ in experience_requirements(posting)] == [3, 2]
    assert parse_required_experience_years(posting) == 3
    assert parse_required_experience_years("Master's degree w/ 3+ YOE or equivalent experience") == 3
    assert parse_required_experience_years("Less than 2 years of software engineering experience") is None


def test_posting_start_and_degree_alternatives_use_source_requirements():
    from openrole.agents.shortlist import assess_shortlist
    from openrole.config import get_settings

    settings = get_settings().model_copy(update={"candidate_years_experience": 2, "candidate_graduation": "May 2027"})
    def assess(text, locations=None):
        return assess_shortlist(
            title="Research Engineer",
            description="An enriched summary without the mandatory requirements.",
            locations=locations or ["San Francisco, CA"],
            raw={"source_job_description": text},
            settings=settings,
        )

    assert assess("<h2>Who you are</h2><p>Hold a PhD; or equivalent experience.</p>").status == "stretch"
    assert assess("<h2>Qualifications</h2><p>Ph.D. or Master's degree in AI.</p>").status == "shortlist"
    assert assess("<h2>Qualifications</h2><p>PhD required.</p>").status == "ineligible"
    assert assess("Graduating December 2026 or Spring 2027 with a relevant degree.").status == "shortlist"
    assert assess("To be eligible, you must graduate by December 2026.").status == "ineligible"
    assert assess("Graduating December 2026 or Spring 2027.", ["Doha, Qatar"]).status == "ineligible"
    assert assess("<h2>Requirements</h2><p>Deep experience building and operating distributed training systems.</p>").status == "needs_evidence"
    assert assess("<h2>Requirements</h2><p>Python.</p><h2>Nice to Have</h2><p>Deep understanding of GPU architecture.</p>").status == "shortlist"
    assert assess("<h2>Responsibilities</h2><p>Maintain services.</p><h2>We're looking for someone who has:</h2><p>Strong background in embedded software development.</p>").status == "needs_evidence"
