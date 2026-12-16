"""Evidence pack for Path A deep resume rewrite (Profile-revamp sources).

Loads what the Profile revamp chat used that OpenRole can reach in-process:
career-ops cv.md / article-digest / profile, local resume PDFs, allowlisted Mac
folders (Canvas exports, research notes), and GitHub project READMEs.

Does not invent claims — only concatenates source text for the rewrite LLM.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import httpx
import yaml

from openrole.config import get_settings
from openrole.integrations.career_ops_bridge import career_ops_root
from openrole.tools.candidate_profile import load_candidate_profile

_MAX_TOTAL = 48_000
_MAX_FILE = 8_000
_TEXT_SUFFIXES = {".md", ".txt", ".tex", ".csv", ".json", ".yml", ".yaml"}
_PDF_SUFFIX = ".pdf"
_DOCX_SUFFIX = ".docx"
_PRIORITY_NAMES = frozenset(
    {"readme.md", "portfolio.js", "story-bank.md", "profile.yml", "cv.md", "article-digest.md"}
)


_PACK_CACHE: dict[str | None, tuple[float, dict[str, Any]]] = {}
_PACK_TTL_S = 3600.0


def build_evidence_pack(*, prefer_resume_label: str | None = None) -> dict[str, Any]:
    """Cached for an hour: it fetches your site, GitHub and READMEs (~20 s) and
    the result is the same for every job tailored in that window."""
    import copy
    import time

    hit = _PACK_CACHE.get(prefer_resume_label)
    if hit and time.monotonic() - hit[0] < _PACK_TTL_S:
        return copy.deepcopy(hit[1])
    pack = _build_evidence_pack(prefer_resume_label=prefer_resume_label)
    if (pack.get("text") or "").strip():
        _PACK_CACHE[prefer_resume_label] = (time.monotonic(), copy.deepcopy(pack))
    return pack


def _build_evidence_pack(*, prefer_resume_label: str | None = None) -> dict[str, Any]:
    settings = get_settings()
    chunks: list[dict[str, str]] = []
    warnings: list[str] = []

    root = career_ops_root()
    if root is not None:
        for name in (
            "cv.md",
            "article-digest.md",
            "modes/_profile.md",
            "config/profile.yml",
            "interview-prep/story-bank.md",
        ):
            path = root / name
            if path.is_file():
                text = _read_text_file(path)
                if text:
                    chunks.append({"source": f"career_ops:{name}", "text": text})
            elif name == "article-digest.md":
                warnings.append("article-digest.md missing — add proof points for richer rewrites")
            elif name == "config/profile.yml":
                # Fallback: yaml may exist but read failed
                pass

    profile = load_candidate_profile(fetch_links=True)
    if profile.get("prompt_context"):
        chunks.append({"source": "candidate_profile", "text": str(profile["prompt_context"])[:_MAX_FILE]})
    warnings.extend(profile.get("warnings") or [])

    for path in settings.candidate_resume_paths_list():
        loaded = _load_path(path)
        if loaded:
            chunks.append(loaded)
        else:
            warnings.append(f"Could not read resume path: {path}")

    for path in settings.candidate_evidence_paths_list():
        if path.is_file():
            loaded = _load_path(path)
            if loaded:
                chunks.append(loaded)
        elif path.is_dir():
            for child in _iter_evidence_files(path, max_files=50):
                loaded = _load_path(child)
                if loaded:
                    chunks.append(loaded)
        else:
            warnings.append(f"Evidence path missing: {path}")

    for repo in settings.candidate_project_repos_list()[:8]:
        readme = _fetch_github_readme(repo)
        if readme:
            chunks.append({"source": f"github_readme:{repo}", "text": readme})
        else:
            warnings.append(f"GitHub README fetch failed: {repo}")

    # Prefer label-matching chunk first when assembling.
    if prefer_resume_label:
        chunks.sort(key=lambda c: 0 if prefer_resume_label.lower() in c["source"].lower() else 1)

    assembled = _assemble(chunks)
    return {
        "text": assembled,
        "sources": [c["source"] for c in chunks],
        "warnings": warnings,
        "early_career_mode": bool(settings.early_career_mode),
        "candidate_name": settings.candidate_name,
        "graduation": settings.candidate_graduation,
        "years_experience": settings.candidate_years_experience,
        "profile": {
            "linkedin": profile.get("linkedin_url"),
            "github": profile.get("github_url"),
            "website": profile.get("website_url"),
            "email": profile.get("email"),
            "phone": profile.get("phone"),
        },
    }


def _assemble(chunks: list[dict[str, str]]) -> str:
    parts: list[str] = []
    total = 0
    for chunk in chunks:
        block = f"### SOURCE: {chunk['source']}\n{chunk['text'].strip()}\n"
        if total + len(block) > _MAX_TOTAL:
            remain = _MAX_TOTAL - total
            if remain > 200:
                parts.append(block[:remain])
            break
        parts.append(block)
        total += len(block)
    return "\n".join(parts)


def _iter_evidence_files(root: Path, *, max_files: int) -> list[Path]:
    """Prefer README / portfolio / story-bank; skip node_modules, .git, venv."""
    skip_parts = {".git", "node_modules", ".venv", "venv", "__pycache__", "third_party"}
    candidates: list[Path] = []
    for child in root.rglob("*"):
        if not child.is_file():
            continue
        if any(part in skip_parts for part in child.parts):
            continue
        suffix = child.suffix.lower()
        if suffix not in _TEXT_SUFFIXES and suffix not in {_PDF_SUFFIX, _DOCX_SUFFIX}:
            continue
        candidates.append(child)

    def sort_key(p: Path) -> tuple[int, int, str]:
        name = p.name.lower()
        priority = 0 if name in _PRIORITY_NAMES else (1 if name.startswith("readme") else 2)
        depth = len(p.relative_to(root).parts)
        return (priority, depth, str(p))

    candidates.sort(key=sort_key)
    return candidates[:max_files]


def _load_path(path: Path) -> dict[str, str] | None:
    if not path.is_file():
        return None
    suffix = path.suffix.lower()
    if suffix in _TEXT_SUFFIXES:
        text = _read_text_file(path)
        if suffix in {".yml", ".yaml"} and text:
            try:
                parsed = yaml.safe_load(text)
                if isinstance(parsed, dict):
                    text = yaml.dump(parsed, default_flow_style=False, allow_unicode=True)
            except yaml.YAMLError:
                pass
        return {"source": str(path), "text": text} if text else None
    if suffix == _DOCX_SUFFIX:
        text = _read_docx(path)
        return {"source": str(path), "text": text} if text else None
    if suffix == _PDF_SUFFIX:
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            pages = []
            for page in reader.pages[:4]:
                pages.append(page.extract_text() or "")
            text = re.sub(r"\s+", " ", "\n".join(pages)).strip()[:_MAX_FILE]
            return {"source": str(path), "text": text} if text else None
        except Exception:
            return None
    return None


def _read_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:_MAX_FILE]
    except OSError:
        return ""


def _read_docx(path: Path) -> str:
    """Plain-text extract from docx (Profile revamp vmock path)."""
    try:
        with zipfile.ZipFile(path) as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        parts = [node.text for node in root.findall(".//w:t", ns) if node.text]
        text = re.sub(r"\s+", " ", " ".join(parts)).strip()
        return text[:_MAX_FILE]
    except (OSError, KeyError, ET.ParseError, zipfile.BadZipFile):
        return ""


def _fetch_github_readme(repo: str) -> str | None:
    raw = repo.strip().rstrip("/")
    m = re.search(r"github\.com/([^/]+)/([^/#?]+)", raw)
    if m:
        owner, name = m.group(1), m.group(2)
    elif "/" in raw and "http" not in raw:
        owner, name = raw.split("/", 1)
    else:
        return None
    url = f"https://raw.githubusercontent.com/{owner}/{name}/main/README.md"
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            resp = client.get(url)
            if resp.status_code >= 400:
                resp = client.get(
                    f"https://raw.githubusercontent.com/{owner}/{name}/master/README.md"
                )
            if resp.status_code >= 400:
                return None
            return resp.text[:_MAX_FILE]
    except Exception:
        return None
