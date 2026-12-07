"""CLI bridge to the sibling career-ops repo (Approach B).

OpenRole owns the UI/DB. Deterministic career-ops Node scripts are invoked via
subprocess with JSON stdout. The career-ops tree is never modified.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openrole.schemas.career_ops import LivenessPayload, LivenessResult

_BRIDGE_DIR = Path(__file__).resolve().parents[3] / "scripts" / "career_ops_bridge"
_DEFAULT_TIMEOUT_S = 120.0
_PDF_TIMEOUT_S = 180.0


class CareerOpsBridgeError(RuntimeError):
    """career-ops CLI failed or is not configured."""


def career_ops_root() -> Path | None:
    from openrole.config import get_settings

    raw = (get_settings().career_ops_root or "").strip()
    if not raw:
        raw = (os.environ.get("CAREER_OPS_ROOT") or "").strip()
    if not raw:
        # Sibling default: JobSearch'27/career-ops next to openrole/
        sibling = Path(__file__).resolve().parents[4] / "career-ops"
        if sibling.is_dir() and (sibling / "liveness-api.mjs").is_file():
            return sibling
        return None
    path = Path(raw).expanduser()
    return path if path.is_dir() else None


def load_resume_tagline(*, targeting_override: str | None = None) -> str:
    """onpage-ml header tagline from career-ops config/profile.yml (user layer)."""
    root = career_ops_root()
    if root is None:
        return ""
    profile_path = root / "config" / "profile.yml"
    if not profile_path.is_file():
        return ""
    try:
        import yaml

        doc = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
        candidate = (doc or {}).get("candidate") or {}
        lead = str(candidate.get("resume_tagline_lead") or "").strip()
        targets = str(targeting_override or candidate.get("resume_tagline_targets") or "").strip()
        full = str(candidate.get("resume_tagline") or "").strip()
        if lead and targets:
            return f"{lead} • {targets}"
        return full
    except Exception:
        return ""


_VERSION_CACHE: tuple[float, dict[str, Any]] | None = None
_VERSION_CACHE_TTL_S = 6 * 60 * 60
_VERSION_FAIL_TTL_S = 30 * 60


def career_ops_version_status(root: Path | None = None) -> dict[str, Any]:
    """Local vs upstream career-ops version (read-only; never applies updates)."""
    global _VERSION_CACHE
    now = datetime.now(timezone.utc).timestamp()
    if _VERSION_CACHE:
        cached_at, cached = _VERSION_CACHE
        ttl = _VERSION_CACHE_TTL_S if cached.get("remote") else _VERSION_FAIL_TTL_S
        if now - cached_at < ttl:
            return dict(cached)
    resolved = root if root is not None else career_ops_root()
    local = _read_career_ops_local_version(resolved)
    out: dict[str, Any] = {
        "local": local,
        "remote": None,
        "status": "unknown" if not local else "local-only",
        "changelog": None,
    }
    if resolved is None:
        out["status"] = "not-configured"
        return out
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return out
    check_script = resolved / "update-system.mjs"
    node = shutil.which("node")
    if not node or not check_script.is_file():
        return out
    try:
        proc = subprocess.run(
            [node, str(check_script), "check"],
            capture_output=True,
            text=True,
            timeout=12.0,
            cwd=str(resolved),
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        out["status"] = "offline"
        # Cache failures too: an offline check used to re-spawn node (and wait
        # up to 12 s) on every tailoring call.
        _VERSION_CACHE = (now, dict(out))
        return out
    payload = None
    stdout = (proc.stdout or "").strip()
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and "status" in parsed:
            payload = parsed
            break
    if payload is None:
        try:
            parsed = json.loads(stdout)
            payload = parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            payload = None
    if not payload:
        _VERSION_CACHE = (now, dict(out))
        return out
    out["status"] = str(payload.get("status") or out["status"])
    if payload.get("local"):
        out["local"] = str(payload["local"])
    if payload.get("remote"):
        out["remote"] = str(payload["remote"])
    if payload.get("changelog"):
        out["changelog"] = str(payload["changelog"])[:500]
    _VERSION_CACHE = (now, dict(out))
    return out


def _read_career_ops_local_version(root: Path | None) -> str | None:
    if root is None:
        return None
    version_file = root / "VERSION"
    if version_file.is_file():
        text = version_file.read_text(encoding="utf-8").strip().split()[0]
        if text:
            return text.lstrip("v")
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            data = json.loads(pkg.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
        ver = data.get("version") if isinstance(data, dict) else None
        return str(ver) if ver else None
    return None


def bridge_status(*, include_version: bool = False) -> dict[str, Any]:
    """Bridge readiness. ``include_version`` runs the (slow, networked) upstream
    version check; tailoring/scout hot paths leave it off."""
    root = career_ops_root()
    node = shutil.which("node")
    wrappers = {
        "liveness": _BRIDGE_DIR / "check_liveness_json.mjs",
        "skill_gap": _BRIDGE_DIR / "skill_gap_json.mjs",
        "verify_facts": _BRIDGE_DIR / "verify_facts_json.mjs",
        "render_pdf": _BRIDGE_DIR / "render_html_pdf_json.mjs",
        "fit_layout": _BRIDGE_DIR / "fit_resume_layout.mjs",
        "build_cv_html": root / "build-cv-html.mjs" if root else None,
    }
    return {
        "configured": root is not None and node is not None,
        "career_ops_root": str(root) if root else None,
        "node": node,
        "liveness_wrapper": str(wrappers["liveness"]) if wrappers["liveness"].is_file() else None,
        "wrappers": {
            k: (str(p) if p and Path(p).is_file() else None)
            for k, p in wrappers.items()
        },
        "liveness_api_present": bool(root and (root / "liveness-api.mjs").is_file()),
        "scan_mjs_present": bool(root and (root / "scan.mjs").is_file()),
        "detect_reposts_present": bool(root and (root / "detect-reposts.mjs").is_file()),
        "jd_skill_gap_present": bool(root and (root / "jd-skill-gap.mjs").is_file()),
        "verify_cv_facts_present": bool(root and (root / "verify-cv-facts.mjs").is_file()),
        "generate_pdf_present": bool(root and (root / "generate-pdf.mjs").is_file()),
        "build_cv_html_present": bool(root and (root / "build-cv-html.mjs").is_file()),
        "cv_md_present": bool(root and (root / "cv.md").is_file()),
        "version": career_ops_version_status(root) if include_version else None,
    }


def _run_node(
    script: Path,
    args: list[str],
    *,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
    extra_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    root = career_ops_root()
    if root is None:
        raise CareerOpsBridgeError(
            "CAREER_OPS_ROOT is not set or path missing. "
            "Set it to your career-ops clone (kept separate from OpenRole)."
        )
    node = shutil.which("node")
    if not node:
        raise CareerOpsBridgeError("node is not on PATH")
    if not script.is_file():
        raise CareerOpsBridgeError(f"Bridge script missing: {script}")

    env = os.environ.copy()
    env["CAREER_OPS_ROOT"] = str(root)
    # Prefer the user Playwright cache — Cursor sandboxes point PLAYWRIGHT_BROWSERS_PATH
    # at an empty temp dir and Chromium launch fails.
    env.pop("PLAYWRIGHT_BROWSERS_PATH", None)
    env.setdefault(
        "PLAYWRIGHT_BROWSERS_PATH",
        str(Path.home() / "Library/Caches/ms-playwright"),
    )
    if extra_env:
        env.update(extra_env)

    try:
        proc = subprocess.run(
            [node, str(script), *args],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            cwd=str(root),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CareerOpsBridgeError(f"career-ops bridge timed out after {timeout_s:.0f}s") from exc

    stdout = (proc.stdout or "").strip()
    if not stdout:
        err = (proc.stderr or "").strip() or f"exit {proc.returncode}"
        raise CareerOpsBridgeError(f"career-ops bridge returned empty stdout: {err}")

    # Prefer last JSON line (scripts may log noise before JSON).
    payload: dict[str, Any] | None = None
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            payload = parsed
            break
    if payload is None:
        try:
            parsed = json.loads(stdout)
            payload = parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            payload = None
    if payload is None:
        raise CareerOpsBridgeError(f"career-ops bridge stdout was not JSON: {stdout[:400]}")
    if not payload.get("ok", True) and "results" not in payload:
        raise CareerOpsBridgeError(payload.get("error") or "career-ops bridge failed")
    return payload


def check_liveness(
    urls: list[str],
    *,
    use_browser: bool = False,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> LivenessPayload:
    """Run career-ops liveness (API-first; optional Playwright) via JSON wrapper."""
    cleaned = [u.strip() for u in urls if u and u.strip()]
    if not cleaned:
        raise CareerOpsBridgeError("No URLs provided for liveness check")

    args = ["--browser", *cleaned] if use_browser else list(cleaned)
    raw = _run_node(_BRIDGE_DIR / "check_liveness_json.mjs", args, timeout_s=timeout_s)
    now = datetime.now(timezone.utc).isoformat()
    results: list[LivenessResult] = []
    for item in raw.get("results") or []:
        if not isinstance(item, dict):
            continue
        results.append(
            LivenessResult(
                url=str(item.get("url") or ""),
                result=item.get("result") or "uncertain",  # type: ignore[arg-type]
                reason=str(item.get("reason") or ""),
                code=str(item.get("code") or ""),
                via=str(item.get("via") or "bridge"),
                checked_at=now,
            )
        )
    if not results:
        raise CareerOpsBridgeError(raw.get("error") or "No liveness results returned")

    # Aggregate: expired wins over uncertain over active when multiple URLs.
    statuses = {r.result for r in results}
    if "expired" in statuses:
        status = "expired"
    elif "uncertain" in statuses and "active" not in statuses:
        status = "uncertain"
    elif "active" in statuses and "uncertain" not in statuses and "expired" not in statuses:
        status = "active"
    elif "active" in statuses:
        status = "active"  # mixed active+uncertain → treat as active with notes
    else:
        status = "uncertain"

    return LivenessPayload(status=status, checked_at=now, results=results)


def run_career_ops_script(
    script_name: str,
    args: list[str] | None = None,
    *,
    timeout_s: float = 300.0,
) -> subprocess.CompletedProcess[str]:
    """Run a script inside CAREER_OPS_ROOT (stdout may be non-JSON). For scan.mjs etc."""
    root = career_ops_root()
    if root is None:
        raise CareerOpsBridgeError("CAREER_OPS_ROOT is not configured")
    node = shutil.which("node")
    if not node:
        raise CareerOpsBridgeError("node is not on PATH")
    script = root / script_name
    if not script.is_file():
        raise CareerOpsBridgeError(f"Script not found in career-ops: {script_name}")
    env = os.environ.copy()
    env["CAREER_OPS_ROOT"] = str(root)
    return subprocess.run(
        [node, str(script), *(args or [])],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        env=env,
        cwd=str(root),
        check=False,
    )


# ── Scout dual-merge: scan.mjs + pipeline.md / scan-history.tsv ───────────


def parse_pipeline_pending(text: str) -> list[dict[str, str]]:
    """Parse career-ops ``data/pipeline.md`` Pending checkbox lines.

    Format: ``- [ ] {url} | {company} | {title} | …``
    """
    hits: list[dict[str, str]] = []
    in_pending = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            in_pending = stripped.lower() in ("## pending", "## pending urls")
            continue
        if not in_pending and stripped.startswith("- ["):
            # Tolerant: accept checkbox lines even without a ## Pending header
            in_pending = True
        if not in_pending:
            continue
        if not stripped.startswith("- ["):
            if stripped.startswith("## "):
                break
            continue
        # - [ ] url | company | title | ...
        body = stripped
        for prefix in ("- [ ] ", "- [x] ", "- [X] "):
            if body.startswith(prefix):
                body = body[len(prefix) :]
                break
        else:
            continue
        parts = [p.strip() for p in body.split("|")]
        if not parts:
            continue
        url = parts[0].strip()
        if not url.startswith("http"):
            continue
        company = parts[1].strip() if len(parts) > 1 else ""
        title = parts[2].strip() if len(parts) > 2 else ""
        posted = ""
        for extra in parts[3:]:
            lower = extra.lower()
            if lower.startswith("posted:"):
                posted = extra.split(":", 1)[1].strip()
                break
        hit = {
            "url": url,
            "company": company,
            "title": title,
            "source": "career_ops",
        }
        if posted:
            hit["posted"] = posted
        hits.append(hit)
    return hits


def parse_scan_history_tsv(
    text: str,
    *,
    limit: int | None = None,
    statuses: frozenset[str] | None = None,
) -> list[dict[str, str]]:
    """Parse career-ops ``data/scan-history.tsv`` (newest rows preferred).

    Columns: url, first_seen, portal, title, company, status, …
    """
    allowed = statuses or frozenset({"added", "new", "pending", ""})
    lines = text.splitlines()
    if not lines:
        return []
    header = lines[0].split("\t")
    col = {name.strip().lower(): i for i, name in enumerate(header)}
    url_i = col.get("url", 0)
    title_i = col.get("title", 3)
    company_i = col.get("company", 4)
    status_i = col.get("status", 5)
    posted_i = col.get("postedat")
    if posted_i is None:
        posted_i = col.get("posted_at")
    if posted_i is None:
        posted_i = col.get("posted")

    rows: list[dict[str, str]] = []
    # File is append-only; walk newest-first
    for line in reversed(lines[1:]):
        if not line.strip():
            continue
        parts = line.split("\t")
        if url_i >= len(parts):
            continue
        url = parts[url_i].strip()
        if not url.startswith("http"):
            continue
        status = parts[status_i].strip().lower() if status_i < len(parts) else ""
        if allowed and status and status not in allowed:
            continue
        title = parts[title_i].strip() if title_i < len(parts) else ""
        company = parts[company_i].strip() if company_i < len(parts) else ""
        posted = ""
        if posted_i is not None and posted_i < len(parts):
            posted = parts[posted_i].strip()
        row = {
            "url": url,
            "company": company,
            "title": title,
            "source": "career_ops",
        }
        if posted:
            row["posted"] = posted
        rows.append(row)
        if limit is not None and len(rows) >= limit:
            break
    return rows


def read_career_ops_scan_files(
    root: Path | None = None,
    *,
    max_hits: int | None = None,
) -> list[dict[str, str]]:
    """Read career-ops Pending URLs + scan-history, deduped by URL.

    Pipeline pending rows come first (freshest scout inbox), then any
    additional ``added``/``new``/``pending`` rows from scan-history.tsv.
    """
    root = root or career_ops_root()
    if root is None:
        raise CareerOpsBridgeError("CAREER_OPS_ROOT is not configured")

    hits: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(rows: list[dict[str, str]]) -> None:
        for hit in rows:
            url = (hit.get("url") or "").strip()
            if not url.startswith("http"):
                continue
            key = url.rstrip("/").lower()
            if key in seen:
                continue
            seen.add(key)
            hits.append(hit)
            if max_hits is not None and len(hits) >= max_hits:
                return

    pipeline = root / "data" / "pipeline.md"
    if pipeline.is_file():
        _add(parse_pipeline_pending(pipeline.read_text(encoding="utf-8", errors="replace")))

    if max_hits is None or len(hits) < max_hits:
        history = root / "data" / "scan-history.tsv"
        if history.is_file():
            remaining = None if max_hits is None else max(0, max_hits - len(hits))
            _add(
                parse_scan_history_tsv(
                    history.read_text(encoding="utf-8", errors="replace"),
                    limit=remaining,
                )
            )

    return hits


def run_career_ops_scan(
    *,
    timeout_s: float = 60.0,
    dry_run: bool = True,
    extra_args: list[str] | None = None,
    since_days: int | None = None,
) -> subprocess.CompletedProcess[str]:
    """Invoke ``node scan.mjs`` with a timeout. Prefer ``--dry-run`` to avoid writes."""
    args: list[str] = []
    if dry_run:
        args.append("--dry-run")
    days = since_days
    if days is None:
        try:
            from openrole.config import get_settings

            days = int(get_settings().scout_max_age_days or 0)
        except Exception:
            days = 30
    extra = list(extra_args or [])
    has_since = any(a == "--since" or a.startswith("--since=") for a in extra)
    if days and days > 0 and not has_since:
        extra.extend(["--since", str(int(days))])
    if extra:
        args.extend(extra)
    try:
        return run_career_ops_script("scan.mjs", args, timeout_s=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise CareerOpsBridgeError(f"scan.mjs timed out after {timeout_s:.0f}s") from exc


def fetch_career_ops_scout_hits(
    *,
    invoke_scan: bool = False,
    scan_timeout_s: float = 60.0,
    dry_run: bool = True,
    max_hits: int | None = None,
    root: Path | None = None,
) -> tuple[list[dict[str, str]], list[str]]:
    """Optional ``scan.mjs`` + always read pipeline/scan-history.

    Returns ``(hits, notes)``. Never raises on scan timeout — falls back to files.
    """
    notes: list[str] = []
    resolved = root or career_ops_root()
    if resolved is None:
        raise CareerOpsBridgeError("CAREER_OPS_ROOT is not configured")

    if invoke_scan:
        try:
            proc = run_career_ops_scan(
                timeout_s=scan_timeout_s,
                dry_run=dry_run,
            )
            if proc.returncode == 0:
                notes.append(
                    f"scan.mjs ok (dry_run={dry_run}, exit=0)"
                )
            else:
                err = (proc.stderr or proc.stdout or "").strip()[:200]
                notes.append(f"scan.mjs exit {proc.returncode}: {err or 'no output'}")
        except CareerOpsBridgeError as exc:
            notes.append(f"scan.mjs skipped: {exc}")
        except Exception as exc:  # noqa: BLE001 — soft fallback to files
            notes.append(f"scan.mjs skipped: {exc}")

    # Prefer pending pipeline (even after a dry-run that did not write).
    # If a real scan completed, pipeline.md is refreshed — re-read either way.
    try:
        hits = read_career_ops_scan_files(resolved, max_hits=max_hits)
    except CareerOpsBridgeError:
        raise
    except Exception as exc:
        raise CareerOpsBridgeError(f"Failed reading career-ops scan data: {exc}") from exc

    if not hits:
        notes.append("No career-ops pipeline/scan-history hits found")
    else:
        notes.append(f"Loaded {len(hits)} career-ops hit(s) from data files")
    return hits, notes


def run_skill_gap(
    *,
    jd_text: str,
    cv_text: str,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Classify JD skills against resume text via career-ops jd-skill-gap (zero LLM)."""
    if not (jd_text or "").strip():
        raise CareerOpsBridgeError("JD text is empty")
    if not (cv_text or "").strip():
        raise CareerOpsBridgeError("CV/resume text is empty")

    with tempfile.TemporaryDirectory(prefix="openrole-skill-gap-") as tmp:
        tmp_path = Path(tmp)
        jd_path = tmp_path / "jd.md"
        cv_path = tmp_path / "cv.md"
        jd_path.write_text(jd_text, encoding="utf-8")
        cv_path.write_text(cv_text, encoding="utf-8")
        return _run_node(
            _BRIDGE_DIR / "skill_gap_json.mjs",
            ["--jd", str(jd_path), "--cv", str(cv_path)],
            timeout_s=timeout_s,
        )


def verify_document_facts(
    *,
    target_text: str,
    source_texts: list[str],
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Fact-gate generated HTML/MD against source resume text via career-ops verify-cv-facts."""
    if not (target_text or "").strip():
        raise CareerOpsBridgeError("Target document text is empty")
    cleaned_sources = [s for s in source_texts if (s or "").strip()]
    if not cleaned_sources:
        raise CareerOpsBridgeError("No source text provided for fact gate")

    with tempfile.TemporaryDirectory(prefix="openrole-facts-") as tmp:
        tmp_path = Path(tmp)
        target_path = tmp_path / "target.html"
        target_path.write_text(target_text, encoding="utf-8")
        source_paths: list[str] = []
        for i, text in enumerate(cleaned_sources):
            p = tmp_path / f"source_{i}.md"
            p.write_text(text, encoding="utf-8")
            source_paths.append(str(p))
        args = ["--target", str(target_path)]
        for sp in source_paths:
            args.extend(["--source", sp])
        return _run_node(
            _BRIDGE_DIR / "verify_facts_json.mjs",
            args,
            timeout_s=timeout_s,
        )


def fit_resume_layout_career_ops(
    *,
    html_path: Path,
    out_path: Path | None = None,
    timeout_s: float = 90.0,
) -> dict[str, Any]:
    """Nudge onpage-ml spacing so a 1-page resume fills Letter without overflow.

    Rewrites HTML in place (or to ``out_path``) using Playwright height measurement.
    Returns layout metrics JSON from ``fit_resume_layout.mjs``.
    """
    html_path = Path(html_path)
    if not html_path.is_file():
        raise CareerOpsBridgeError(f"HTML not found: {html_path}")
    dest = Path(out_path) if out_path else html_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    script = _BRIDGE_DIR / "fit_resume_layout.mjs"
    if not script.is_file():
        raise CareerOpsBridgeError(f"fit_resume_layout.mjs missing under {_BRIDGE_DIR}")
    return _run_node(
        script,
        ["--html", str(html_path), "--out", str(dest)],
        timeout_s=timeout_s,
    )


def render_html_to_pdf_career_ops(
    *,
    html_path: Path,
    pdf_path: Path,
    format: str = "letter",
    timeout_s: float = _PDF_TIMEOUT_S,
) -> dict[str, Any]:
    """Render HTML→PDF via career-ops generate-pdf.mjs (Playwright). Output stays at pdf_path."""
    html_path = Path(html_path)
    pdf_path = Path(pdf_path)
    if not html_path.is_file():
        raise CareerOpsBridgeError(f"HTML not found: {html_path}")
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    return _run_node(
        _BRIDGE_DIR / "render_html_pdf_json.mjs",
        ["--html", str(html_path), "--out", str(pdf_path), "--format", format],
        timeout_s=timeout_s,
    )


def build_cv_html_career_ops(
    *,
    payload: dict[str, Any] | Path,
    output_html: Path,
    template: Path | None = None,
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Run career-ops ``build-cv-html.mjs`` → ATS-safe HTML using cv-template.html.

    ``payload`` is either a dict (written to a temp JSON) or a path to an existing JSON file.
    Output HTML is written to ``output_html`` (OpenRole documents dir — never into career-ops).
    """
    root = career_ops_root()
    if root is None:
        raise CareerOpsBridgeError("CAREER_OPS_ROOT missing — cannot build career-ops CV HTML")
    script = root / "build-cv-html.mjs"
    if not script.is_file():
        raise CareerOpsBridgeError(f"build-cv-html.mjs missing under {root}")

    output_html = Path(output_html)
    output_html.parent.mkdir(parents=True, exist_ok=True)

    tmp_json: Path | None = None
    try:
        if isinstance(payload, Path):
            json_path = Path(payload)
            if not json_path.is_file():
                raise CareerOpsBridgeError(f"CV JSON not found: {json_path}")
        else:
            fd, name = tempfile.mkstemp(prefix="openrole-cv-", suffix=".json")
            os.close(fd)
            tmp_json = Path(name)
            tmp_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            json_path = tmp_json

        args = [str(json_path), str(output_html)]
        if template is not None:
            args.append(str(template))
        elif (root / "templates" / "cv-template.onpage-ml.html").is_file():
            args.append(str(root / "templates" / "cv-template.onpage-ml.html"))
        elif (root / "templates" / "cv-template.html").is_file():
            args.append(str(root / "templates" / "cv-template.html"))

        node = shutil.which("node")
        if not node:
            raise CareerOpsBridgeError("node is not on PATH")
        env = os.environ.copy()
        env["CAREER_OPS_ROOT"] = str(root)
        proc = subprocess.run(
            [node, str(script), *args],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            cwd=str(root),
        )
        if proc.returncode != 0:
            raise CareerOpsBridgeError(
                f"build-cv-html.mjs failed ({proc.returncode}): "
                f"{(proc.stderr or proc.stdout or '')[-800:]}"
            )
        if not output_html.is_file():
            raise CareerOpsBridgeError("build-cv-html.mjs did not write output HTML")
        report: dict[str, Any] = {"ok": True, "path": str(output_html), "via": "career_ops_build_cv_html"}
        # Last JSON line from stdout if present
        for line in reversed((proc.stdout or "").strip().splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    parsed = json.loads(line)
                    if isinstance(parsed, dict):
                        report.update(parsed)
                        report["ok"] = True
                        break
                except json.JSONDecodeError:
                    pass
        return report
    finally:
        if tmp_json is not None:
            try:
                tmp_json.unlink(missing_ok=True)
            except OSError:
                pass


def lightweight_fact_gate(target_text: str, source_text: str) -> dict[str, Any]:
    """Python fallback when career-ops verify is unavailable.

    Flags metric-like tokens (numbers with %, $, x, or large counts) in the target
    that do not appear in the source. Never invents claims — only blocks.
    """
    import re

    source_norm = (source_text or "").lower()
    invented: list[str] = []
    patterns = [
        re.compile(r"\b\d+(?:\.\d+)?\s?%", re.I),
        re.compile(r"(?<![\w])[$€£]\s?\d[\d,.]*(?:\s?[kKmMbB])?"),
        re.compile(r"\b\d+(?:\.\d+)?\s?x\b", re.I),
        re.compile(r"\b\d{1,3}(?:,\d{3})+\+?\b"),
        re.compile(r"\b\d{2,}\+?\b"),
    ]
    # Whole numbers present in the source. The old check concatenated every
    # digit in the source into one string, so an invented "15%" passed whenever
    # "15" appeared anywhere (inside "93.15%", "2015", a phone number...).
    def _value(token: str) -> float | None:
        cleaned = re.sub(r"[^\d.]", "", token.replace(",", ""))
        try:
            return float(cleaned) if cleaned and cleaned != "." else None
        except ValueError:
            return None

    source_values = [
        v for v in (_value(t) for t in re.findall(r"\d[\d,]*(?:\.\d+)?", source_text or "")) if v is not None
    ]

    def _supported(claim: str) -> bool:
        # Literal match only on number boundaries ("15%" must not match "93.15%").
        if re.search(rf"(?<![\d.,]){re.escape(claim.lower())}(?![\d])", source_norm):
            return True
        value = _value(claim)
        if value is None:
            return True
        for src in source_values:
            if src == value:
                return True
            # Rounding is fine ("93%" from "93.15%"), digit fragments are not.
            if value == int(value) and abs(src - value) < 0.5 and src >= 1:
                return True
        return False

    seen: set[str] = set()
    flagged_values: set[float] = set()
    text = target_text or ""
    for pat in patterns:
        for m in pat.finditer(text):
            # Skip fragments of a larger number ("000" inside "10,000").
            if m.start() > 0 and text[m.start() - 1] in ",." and text[m.start() - 2 : m.start() - 1].isdigit():
                continue
            claim = m.group(0).strip()
            key = claim.lower().replace(" ", "")
            if key in seen:
                continue
            seen.add(key)
            if not _supported(claim):
                value = _value(claim)
                if value is not None and value in flagged_values:
                    continue
                if value is not None:
                    flagged_values.add(value)
                invented.append(claim)
    verdict = "block" if invented else "pass"
    return {
        "ok": True,
        "verdict": verdict,
        "invented": invented,
        "unsupportedFacts": [],
        "forbidden": [],
        "warnings": [],
        "source": "openrole_lightweight",
    }
