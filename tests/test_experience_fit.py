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
    for sep in ("–", "-", "—", "to"):
        assert assess(f"Required graduation date: December 2026 {sep} June 2027.").status == "shortlist"
    assert assess("Required graduation date: December 2026 – April 2027.").status == "ineligible"
    assert assess("Required graduation date: December 2026 or June 2027.").status == "ineligible"
    assert assess("Graduating December 2026 or Spring 2027.", ["Doha, Qatar"]).status == "ineligible"
    assert assess("<h2>Requirements</h2><p>Deep experience building and operating distributed training systems.</p>").status == "needs_evidence"
    assert assess("<h2>Requirements</h2><p>Python.</p><h2>Nice to Have</h2><p>Deep understanding of GPU architecture.</p>").status == "shortlist"
    assert assess("<h2>Responsibilities</h2><p>Maintain services.</p><h2>We're looking for someone who has:</h2><p>Strong background in embedded software development.</p>").status == "needs_evidence"


def test_requirements_after_a_responsibilities_section_are_read():
    """Postings follow "What you'll do" with headings like "What you have"; those lines count."""
    from openrole.agents.experience_fit import experience_requirements

    posting = (
        "<h2>About us</h2><p>We have a 25+ year track record of innovation.</p>"
        "<h2>What You'll Do</h2><ul><li>Build training infrastructure</li></ul>"
        "<h2>What you have</h2><ul><li>7+ years of experience as an engineer in ML infra</li></ul>"
        "<h2>Benefits</h2><ul><li>Health insurance</li><li>Sabbatical after 5+ years</li></ul>"
    )
    assert [n for n, _ in experience_requirements(posting)] == [7]
    years = parse_required_experience_years
    assert years("5+ years of demonstrable experience as a Security Engineer") == 5
    assert years("You are a senior engineer (5+ years) who has shipped") == 5
    assert years("2-8+ years of experience in ML or a strong recent graduate") == 2


def test_clearance_wordings_and_phd_options():
    from openrole.agents.shortlist import assess_shortlist
    from openrole.config import get_settings

    settings = get_settings().model_copy(update={"candidate_years_experience": 2})

    def status(lines):
        text = "<h2>Requirements</h2><ul>" + "".join(f"<li>{line}</li>" for line in lines) + "</ul>"
        return assess_shortlist(
            title="Software Engineer",
            description=text,
            locations=["Costa Mesa, CA"],
            raw={},
            settings=settings,
        ).status

    for line in [
        "Top Secret SCI security clearance",
        "Eligibility and willingness to obtain a US Security clearance",
        "Ability to obtain a Secret-level clearance",
    ]:
        assert status(["BS in Computer Science", line]) == "ineligible", line
    assert status(["BS in Computer Science", "No security clearance required"]) != "ineligible"
    assert status(["BS or MS in Computer Science,", "or PhD in a relevant field"]) != "ineligible"
