"""Tests for resume-aware job scoring."""

from openrole.agents.job_scorer import build_resume_corpus, score_job_relevance, should_run_resume_analysis
from openrole.schemas.job import ParsedJob


def test_score_high_for_ml_overlap():
    profile = {
        "role_search": "machine learning engineer",
        "resumes": [{"text": "PyTorch deep learning NLP LLM training inference Python"}],
    }
    job = ParsedJob(
        title="Machine Learning Engineer",
        company_name="Acme",
        description=(
            "We need PyTorch, deep learning, and LLM inference experience. You will build "
            "evaluation pipelines, fine-tune transformer models in Python, and ship them with "
            "Docker and Kubernetes. New grads and early career engineers are welcome to apply."
        ),
    )
    score = score_job_relevance(job, profile=profile)
    assert score >= 50


def test_score_low_without_overlap():
    profile = {"role_search": "accountant", "resumes": [{"text": "GAAP bookkeeping payroll"}]}
    job = ParsedJob(
        title="Senior ML Researcher",
        company_name="Acme",
        description="Kubernetes distributed systems only.",
    )
    score = score_job_relevance(job, profile=profile)
    assert score < 40


def test_should_run_resume_analysis_threshold():
    assert should_run_resume_analysis(75, threshold=70)
    assert not should_run_resume_analysis(50, threshold=70)


def test_build_resume_corpus_includes_role_search():
    corpus = build_resume_corpus({"role_search": "AI security", "resumes": [{"text": "foo"}]})
    assert "AI security" in corpus
    assert "foo" in corpus


def test_fit_model_core_rules():
    from openrole.agents.fit_model import score_fit

    long = " Python PyTorch LLM agents evaluation safety. " * 8
    good = score_fit(ParsedJob(title="AI Security Engineer, New Grad 2027", company_name="A",
                               description=long, locations=["San Francisco, CA"]))
    assert not good.rejected and good.score >= 80
    assert score_fit(ParsedJob(title="Staff ML Engineer", company_name="A", description=long)).rejected
    assert score_fit(ParsedJob(title="Internal Tools Engineer", company_name="A", description=long)).rejected is False
    phd = score_fit(ParsedJob(title="Research Scientist", company_name="A", description=long + " PhD required."))
    assert phd.reject_reason == "requires a PhD"
    abroad = score_fit(ParsedJob(title="ML Engineer", company_name="A", description=long, locations=["Toronto, Canada"]))
    assert abroad.rejected
    infra = score_fit(ParsedJob(title="Infrastructure Engineer", company_name="A",
                                description=long + " VMware vSphere mainframe COBOL"))
    assert infra.score < 50
