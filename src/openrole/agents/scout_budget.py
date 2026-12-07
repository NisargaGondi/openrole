"""Per-run fetch and LLM budgets derived from the user's target ingest count."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from openrole.schemas.job import ParsedJob

# Soft ceilings when the user opts into unlimited ingest (still avoid runaway API bills).
_UNLIMITED_DISCOVERY = 5_000
_UNLIMITED_CANDIDATES = 2_000
_UNLIMITED_LLM = 1_000
_UNLIMITED_TARGET = 10_000


@dataclass(frozen=True)
class ScoutRunBudget:
    """Caps discovery + LLM work from a single target ingest count.

    The Scout UI slider is the **total** number of new roles to save this run
    (not per search term). Pass ``results_per_term <= 0`` for unlimited
    (soft-capped) discovery — intended when the user wants every new hit.
    """

    target_new_ingests: int
    num_terms: int
    unlimited: bool = False

    @classmethod
    def from_settings(cls, *, results_per_term: int | None, search_terms: list[str]) -> ScoutRunBudget:
        # ``results_per_term`` is the historical API field name; treat it as the
        # total ingest target the user asked for. 0 / negative → unlimited.
        unlimited = results_per_term is not None and int(results_per_term) <= 0
        if unlimited:
            return cls(
                target_new_ingests=_UNLIMITED_TARGET,
                num_terms=max(1, len(search_terms)),
                unlimited=True,
            )
        target = max(1, int(results_per_term or 1))
        return cls(
            target_new_ingests=target,
            num_terms=max(1, len(search_terms)),
            unlimited=False,
        )

    @property
    def max_discovery(self) -> int:
        """Limit how many new, distinct postings Scout inspects."""
        if self.unlimited:
            return _UNLIMITED_DISCOVERY
        return max(30, min(400, self.target_new_ingests * 6))

    @property
    def max_raw_discovery(self) -> int:
        """Bound work even when most results have already been seen."""
        # Raw postings only cost a title check; company boards list hundreds,
        # so a 3x ceiling ended runs before LinkedIn/Indeed were searched.
        return self.max_discovery if self.unlimited else self.max_discovery * 8

    @property
    def max_candidate_hits(self) -> int:
        """Stop collecting pending (pre-LLM) candidates past this count."""
        if self.unlimited:
            return _UNLIMITED_CANDIDATES
        return max(10, min(150, int(math.ceil(self.target_new_ingests * 2.5))))

    @property
    def max_llm_prepare(self) -> int:
        """Cap expensive refetch + LLM enrich calls per run."""
        if self.unlimited:
            return _UNLIMITED_LLM
        return max(
            self.target_new_ingests + 2,
            min(self.max_candidate_hits, int(math.ceil(self.target_new_ingests * 2.5))),
        )

    @property
    def jobspy_results_per_term(self) -> int:
        """Give targeted terms enough depth while bounding each search."""
        if self.unlimited:
            return max(25, math.ceil(80 / self.num_terms))
        return max(10, min(30, math.ceil(self.target_new_ingests * 4 / self.num_terms)))

    @property
    def handshake_results_per_term(self) -> int:
        if self.unlimited:
            return self.jobspy_results_per_term
        return max(3, math.ceil(self.target_new_ingests / self.num_terms))

    @property
    def max_tavily_companies(self) -> int:
        if self.unlimited:
            return 40
        return max(2, min(8, self.target_new_ingests // 3 + 1))

    @property
    def max_tavily_url_hits(self) -> int:
        return self.max_discovery

    @property
    def max_tavily_results_per_query(self) -> int:
        if self.unlimited:
            return 10
        return max(3, min(6, math.ceil(self.target_new_ingests / self.num_terms)))

    @property
    def max_ats_companies(self) -> int:
        # Public board APIs are free and now fetched in parallel; they are the
        # best source of on-target roles, so scan far more than 8 per run.
        if self.unlimited:
            return 120
        return max(10, min(60, self.target_new_ingests * 2))

    @property
    def max_jobs_per_ats_board(self) -> int:
        if self.unlimited:
            return 40
        return max(3, min(12, math.ceil(self.target_new_ingests / max(2, self.num_terms))))

    @property
    def use_compact_tavily_queries(self) -> bool:
        """Fewer Tavily queries when the user asked for a small batch."""
        return (not self.unlimited) and self.target_new_ingests <= 15


def select_jobs_matching_terms(
    jobs: list[ParsedJob],
    search_terms: list[str],
    *,
    limit: int,
) -> list[ParsedJob]:
    """Keep the most relevant postings from a full ATS board listing."""
    if not jobs or limit <= 0:
        return []
    if len(jobs) <= limit:
        return jobs

    term_tokens: list[str] = []
    for term in search_terms:
        term_tokens.extend(w for w in re.split(r"[\s,/\-]+", term.lower()) if len(w) > 2)

    def _score(job: ParsedJob) -> int:
        title = (job.title or "").lower()
        blob = f"{title} {(job.description or '')[:400].lower()}"
        return sum(1 for tok in term_tokens if tok in blob)

    ranked = sorted(jobs, key=_score, reverse=True)
    matched = [j for j in ranked if _score(j) > 0]
    return (matched or ranked)[:limit]
