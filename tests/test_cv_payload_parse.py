"""Tests for career-ops cv.md → build-cv-html JSON payload parsing."""

from __future__ import annotations

from openrole.agents.document_factory import build_career_ops_cv_payload

_SAMPLE_CV = """# CV -- Nisarga Gondi

**Location:** Pittsburgh, PA
**Email:** candidate@example.com
**Phone:** +1 (555) 010-0000
**LinkedIn:** linkedin.com/in/nisarga-gondi-471751249
**Portfolio:** nisargagondi.github.io
**GitHub:** github.com/NisargaGondi

## Professional Summary

MS AI Engineering student building applied ML systems.

## Work Experience

### CyLab, Carnegie Mellon University -- Pittsburgh, PA

**Summer Research Intern**
May 2026 – August 2026

- Built SED defense for LLM agents
- Benchmarked in Python

**Research Assistant**
November 2025 – Present

- Mobile scam detection research

### Ericsson -- Bangalore, India

**Software Development Engineer Intern**
March 2025 – July 2025

- Helm chart generation for 5G clusters

### Samsung Prism -- Bangalore, India

**Research and Development Intern**
March 2024 – September 2024

- Bixby Smart Notification with ONNX

## Projects

- **OpenRole: AI Job Search Agent** (CMU 14-789) — LangGraph multi-agent system
- **Trip Master** (BMSCE) — AI travel planner

## Education

- **MS Artificial Intelligence Engineering – Information Security**, Carnegie Mellon University, Information Networking Institute (Aug 2025 – May 2027). Coursework: Intro to Info Sec, Deep Learning
- **Bachelor of Engineering**, Visvesvaraya Technological University / B.M.S. College of Engineering (Dec 2021 – June 2025). Coursework: ML, Cryptography

## Skills

- **ML/AI:** PyTorch, ONNX, MLOps
- **Infra / DevOps:** Docker, Kubernetes, Helm
- **Languages:** Python, Go, Kotlin
"""


def test_cv_payload_parses_companies_and_competencies():
    payload = build_career_ops_cv_payload(
        resume_text=_SAMPLE_CV,
        company="Twin Prime",
        role="Software Engineer",
        skill_gap={"existing": [], "supportedByResume": [], "gap": []},
    )
    companies = [e["company"] for e in payload["experience"]]
    assert companies == [
        "CyLab, Carnegie Mellon University",
        "CyLab, Carnegie Mellon University",
        "Ericsson",
        "Samsung Prism",
    ]
    assert "Company" not in companies
    assert payload["experience"][0]["role"] == "Summer Research Intern"
    assert payload["experience"][0]["dates"] == "May 2026 – August 2026"
    assert payload["experience"][0]["location"] == "Pittsburgh, PA"
    assert payload["competencies"], "competencies should fall back from Skills section"
    assert "Kubernetes" in payload["competencies"] or "Docker" in payload["competencies"]
    assert payload["education"][0]["title"].startswith("MS Artificial")
    assert "Carnegie Mellon" in payload["education"][0]["org"]
    assert "**" not in payload["education"][0]["title"]
    assert payload["projects"][0]["name"].startswith("OpenRole")
    assert payload["skills"][0]["category"] == "ML/AI"


def test_cv_payload_uses_skill_gap_competencies_when_present():
    payload = build_career_ops_cv_payload(
        resume_text=_SAMPLE_CV,
        company="Twin Prime",
        role="SE",
        skill_gap={
            "existing": ["Kubernetes", "Helm"],
            "supportedByResume": ["Python"],
            "gap": ["Rust"],
        },
    )
    assert payload["competencies"][:3] == ["Kubernetes", "Helm", "Python"]
    assert "Rust" not in payload["competencies"]
