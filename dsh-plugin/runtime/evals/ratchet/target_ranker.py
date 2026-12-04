"""Pure scoring target for controlled brain_search reranking. No I/O or provider calls."""

TITLE_WEIGHT = 4.0
COVERAGE_WEIGHT = 1.0
RETRIEVAL_WEIGHT = 0.0
FUSION_WEIGHT = 1.0


def fuse(title_hits: int, coverage_hits: int, retrieval_score: float = 0.0) -> float:
    lexical = TITLE_WEIGHT * title_hits + COVERAGE_WEIGHT * coverage_hits
    return FUSION_WEIGHT * lexical + RETRIEVAL_WEIGHT * retrieval_score


def rank_candidates(candidates: list[dict], terms: list[str]) -> list[dict]:
    """Stable ranking preserves the existing database order when scores tie."""
    scored = []
    for candidate in candidates:
        title = candidate.get("_rank_title", candidate["title"]).casefold()
        content = candidate.get("_rank_content", candidate["excerpt"] + " " + candidate["match_excerpt"]).casefold()
        title_hits = sum(term in title for term in terms)
        coverage_hits = sum(term in title or term in content for term in terms)
        scored.append({**candidate, "rank_score": fuse(title_hits, coverage_hits)})
    return sorted(scored, key=lambda item: -item["rank_score"])
