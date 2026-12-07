"""STAR story bank — seed from resume/CV + evaluation strengths; match to questions."""

from __future__ import annotations

import json
import re
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openrole.config import _REPO_ROOT, get_settings
from openrole.db.models import Job
from openrole.db.session import session_scope
from openrole.schemas.application import StarBank, StarMatch, StarStory
from openrole.tools.candidate_profile import load_candidate_profile

_STAR_BANK_PATH = _REPO_ROOT / "data" / "star_bank.json"

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "in",
        "on",
        "at",
        "to",
        "for",
        "of",
        "with",
        "you",
        "me",
        "my",
        "your",
        "i",
        "we",
        "they",
        "it",
        "is",
        "was",
        "were",
        "are",
        "be",
        "been",
        "have",
        "had",
        "has",
        "do",
        "did",
        "does",
        "tell",
        "about",
        "time",
        "when",
        "how",
        "give",
        "example",
        "describe",
        "situation",
        "where",
        "what",
    }
)

_BULLET_RE = re.compile(r"^[-*•]\s+(.{40,400})$")
_TAG_HINTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\blead|led|mentor|manag", re.I), "leadership"),
    (re.compile(r"\bcollabor|cross[- ]functional|team", re.I), "collaboration"),
    (re.compile(r"\bconflict|disagree|pushback", re.I), "conflict"),
    (re.compile(r"\bambiguit|unclear|undefined", re.I), "ambiguity"),
    (re.compile(r"\bfail|mistak|postmortem|incident", re.I), "failure"),
    (re.compile(r"\bperform|optim|latency|scale|throughput", re.I), "performance"),
    (re.compile(r"\bsecurity|vulnerab|threat|auth", re.I), "security"),
    (re.compile(r"\bml|machine learning|model|pytorch|train", re.I), "ml"),
    (re.compile(r"\bpipeline|ingest|etl|data", re.I), "data"),
    (re.compile(r"\bship|launch|product|user", re.I), "delivery"),
)


class StarBankError(Exception):
    pass


def star_bank_path() -> Path:
    return _STAR_BANK_PATH


def load_star_bank() -> StarBank:
    path = star_bank_path()
    if not path.is_file():
        return StarBank()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StarBankError(f"Could not read star bank: {exc}") from exc
    if isinstance(data, dict) and "stories" in data:
        return StarBank.model_validate(data)
    if isinstance(data, list):
        return StarBank(stories=[StarStory.model_validate(s) for s in data])
    return StarBank()


def save_star_bank(bank: StarBank) -> Path:
    path = star_bank_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(bank.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


def sync_star_bank(*, job_id: str | None = None) -> dict[str, Any]:
    """
    Seed/refresh STAR bank from resume bullets + optional evaluation soft strengths.
    Merges by story id (does not delete user-curated stories with source != auto).
    """
    profile = load_candidate_profile(fetch_links=False)
    existing = load_star_bank()
    by_id = {s.id: s for s in existing.stories}

    auto_stories = _stories_from_resumes(profile)
    if job_id:
        auto_stories.extend(_stories_from_evaluation(job_id))

    added = 0
    updated = 0
    for story in auto_stories:
        prev = by_id.get(story.id)
        if prev is None:
            by_id[story.id] = story
            added += 1
        elif (prev.source or "").startswith("auto:"):
            by_id[story.id] = story
            updated += 1
        # else: keep user-curated

    bank = StarBank(
        stories=list(by_id.values()),
        synced_at=datetime.now(timezone.utc).isoformat(),
        source="openrole",
    )
    path = save_star_bank(bank)

    # Optionally mirror onto job.raw_payload for job-scoped consumers
    if job_id:
        _persist_bank_on_job(job_id, bank)

    return {
        "status": "ok",
        "path": str(path),
        "story_count": len(bank.stories),
        "added": added,
        "updated": updated,
        "synced_at": bank.synced_at,
    }


def match_stories_to_questions(
    questions: list[str],
    *,
    jd_text: str = "",
    top_n: int = 1,
    bank: StarBank | None = None,
) -> list[StarMatch]:
    """Token/tag score matcher (career-ops match-star inspired; zero-LLM)."""
    bank = bank or load_star_bank()
    if not bank.stories:
        return []

    jd_tokens = tokenize(jd_text)
    matches: list[StarMatch] = []
    for q in questions:
        q = (q or "").strip()
        if not q:
            continue
        q_tokens = tokenize(q)
        ranked = sorted(
            ((s, score_story(s, q_tokens, jd_tokens)) for s in bank.stories),
            key=lambda x: x[1],
            reverse=True,
        )
        for story, sc in ranked[: max(1, top_n)]:
            matches.append(
                StarMatch(
                    question=q,
                    story_id=story.id,
                    title=story.title,
                    score=float(sc),
                    tags=list(story.tags),
                    prose=story.prose(),
                )
            )
    return matches


def tokenize(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9\s]", " ", (text or "").lower()).split()


def score_story(story: StarStory, query_tokens: list[str], jd_tokens: list[str]) -> float:
    signal = [t for t in query_tokens if t not in _STOPWORDS]
    s = 0.0
    tag_tokens = set()
    for tag in story.tags:
        tag_tokens.update(tokenize(tag))
    for token in signal:
        if token in tag_tokens:
            s += 3
    title_tokens = tokenize(f"{story.title} {story.theme}")
    for token in signal:
        if token in title_tokens:
            s += 2
    body_tokens = tokenize(f"{story.action} {story.result}")
    for token in signal:
        if token in body_tokens:
            s += 1
    if jd_tokens:
        jd_signal = {t for t in jd_tokens if t not in _STOPWORDS}
        for tag in story.tags:
            if any(t in jd_signal for t in tokenize(tag)):
                s += 2
    return s


def _resume_text_with_lines(resume: dict[str, Any]) -> str:
    """The profile collapses whitespace for prompts, which hides bullet lines;
    text résumés are re-read with their lines so their bullets become stories."""
    path = Path(str(resume.get("path") or ""))
    if path.suffix.lower() in {".md", ".txt", ".tex"}:
        try:
            return path.read_text(encoding="utf-8", errors="replace")[:12_000]
        except OSError:
            pass
    return resume.get("text") or ""


def _stories_from_resumes(profile: dict[str, Any]) -> list[StarStory]:
    stories: list[StarStory] = []
    resumes = list(profile.get("resumes") or [])
    notes = profile.get("profile_notes") or ""
    texts: list[tuple[str, str]] = []
    for r in resumes:
        label = r.get("label") or r.get("path") or "resume"
        texts.append((str(label), _resume_text_with_lines(r)))
    if notes:
        texts.append(("profile.md", notes))

    # Also try cv.md next to resumes / career-ops sibling if configured
    for cv_path in _candidate_cv_paths():
        try:
            texts.append((cv_path.name, cv_path.read_text(encoding="utf-8", errors="replace")[:12_000]))
        except OSError:
            continue

    seen_hashes: set[str] = set()
    for source_label, text in texts:
        for bullet in _extract_bullets(text):
            h = hashlib.sha1(bullet.encode("utf-8")).hexdigest()[:10]
            if h in seen_hashes:
                continue
            seen_hashes.add(h)
            tags = _infer_tags(bullet)
            title = _title_from_bullet(bullet)
            stories.append(
                StarStory(
                    id=f"auto-resume-{h}",
                    title=title,
                    theme=tags[0] if tags else "experience",
                    source=f"auto:resume:{source_label}",
                    situation=f"In a recent role/project relevant to {title.lower()}.",
                    task="Deliver impact against a concrete technical or product goal.",
                    action=bullet,
                    result="Outcome captured in resume bullet — expand with metrics before interview.",
                    tags=tags,
                )
            )
            if len(stories) >= 40:
                return stories
    return stories


def _stories_from_evaluation(job_id: str) -> list[StarStory]:
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return []
        raw = dict(job.raw_payload or {})
        company = job.company.name if job.company else ""
        title = job.title or ""

    evaluation = raw.get("evaluation") or {}
    ms = evaluation.get("machine_summary") or {}
    strengths = list(ms.get("top_strengths") or evaluation.get("top_strengths") or [])
    soft = list(ms.get("soft_gaps") or [])
    # Soft gaps are warnings, not stories — only strengths seed STAR
    stories: list[StarStory] = []
    for i, strength in enumerate(strengths[:12]):
        text = str(strength).strip()
        if len(text) < 12:
            continue
        h = hashlib.sha1(f"{job_id}:{text}".encode()).hexdigest()[:10]
        tags = _infer_tags(text) or ["strength", "fit"]
        stories.append(
            StarStory(
                id=f"auto-eval-{h}",
                title=_title_from_bullet(text),
                theme="evaluation_strength",
                source=f"auto:evaluation:{job_id}",
                situation=f"Evaluation of {company} — {title} highlighted this strength.",
                task="Demonstrate this strength with a concrete STAR example in the application.",
                action=text,
                result="Use as an anchor; flesh out Situation/Task/Result from real experience.",
                tags=tags,
            )
        )
        _ = i
    # Persist soft strengths note as tags only — never fabricate results from soft_gaps
    _ = soft
    return stories


def _persist_bank_on_job(job_id: str, bank: StarBank) -> None:
    with session_scope() as session:
        from openrole.db.repository import job_for_payload_update  # locks before reading the JSON
        job = job_for_payload_update(session, job_id)
        if job is None:
            return
        payload = dict(job.raw_payload or {})
        payload["star_bank"] = {
            "synced_at": bank.synced_at,
            "story_count": len(bank.stories),
            "story_ids": [s.id for s in bank.stories[:50]],
        }
        job.raw_payload = payload
        session.commit()


def _candidate_cv_paths() -> list[Path]:
    paths: list[Path] = []
    local = _REPO_ROOT / "cv.md"
    if local.is_file():
        paths.append(local)
    settings = get_settings()
    root = settings.career_ops_root
    if root:
        cv = Path(root).expanduser() / "cv.md"
        if cv.is_file() and cv not in paths:
            paths.append(cv)
    return paths


def _extract_bullets(text: str) -> list[str]:
    bullets: list[str] = []
    for line in (text or "").splitlines():
        m = _BULLET_RE.match(line.strip())
        if m:
            bullets.append(m.group(1).strip().rstrip("."))
    return bullets


def _infer_tags(text: str) -> list[str]:
    tags: list[str] = []
    for pattern, tag in _TAG_HINTS:
        if pattern.search(text) and tag not in tags:
            tags.append(tag)
    # keyword crumbs
    for tok in tokenize(text):
        if tok in {"python", "pytorch", "kubernetes", "aws", "security", "ml", "llm"} and tok not in tags:
            tags.append(tok)
    return tags[:8]


def _title_from_bullet(bullet: str) -> str:
    words = bullet.split()
    clipped = " ".join(words[:8])
    if len(clipped) < len(bullet):
        clipped += "…"
    return clipped[0].upper() + clipped[1:] if clipped else "Experience story"
