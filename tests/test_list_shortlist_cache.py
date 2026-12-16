"""The Jobs list caches shortlist verdicts without ever serving a stale one."""

from __future__ import annotations

from types import SimpleNamespace

from openrole.api import serialize


def _job(description: str, **kw):
    return SimpleNamespace(id="job-1", title="Machine Learning Engineer, New Grad", description=description,
                           locations=["New York, NY"], source_platform="greenhouse", **kw)


def test_cached_status_matches_a_fresh_assessment_and_follows_every_input(monkeypatch):
    from openrole.agents.shortlist import assess_shortlist

    calls = []
    real = assess_shortlist

    def counting(**kw):
        calls.append(1)
        return real(**kw)

    monkeypatch.setattr("openrole.agents.shortlist.assess_shortlist", counting)
    from openrole.agents import shortlist

    shortlist._ASSESS_CACHE.clear()
    text = "<p>Build ML systems. BS or MS in Computer Science.</p>" * 30
    job, raw = _job(text), {"source_job_description": text, "source_job_employer_verified": True}

    first = serialize.list_shortlist_status(job, raw)
    assert first == real(title=job.title, description=text, locations=job.locations, raw=raw,
                         source_platform=job.source_platform).status
    assert serialize.list_shortlist_status(job, raw) == first and len(calls) == 1  # served from the cache

    phd = text + "<p>Minimum qualifications: currently completing a PhD degree.</p>"
    changed = serialize.list_shortlist_status(_job(phd), {**raw, "source_job_description": phd})
    assert len(calls) == 2 and changed == "ineligible"  # same job id, new text: assessed again

    serialize.list_shortlist_status(job, {**raw, "source_refresh": {"status": "closed"}})
    assert len(calls) == 3  # a payload field the verdict reads changed

    monkeypatch.setenv("CANDIDATE_YEARS_EXPERIENCE", "7")
    from openrole.config import get_settings

    get_settings.cache_clear()
    serialize.list_shortlist_status(job, raw)
    assert len(calls) == 4  # settings are part of the key
