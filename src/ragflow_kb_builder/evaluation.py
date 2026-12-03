"""Measure retrieval of labeled source documents at the original chunk ranks."""

from __future__ import annotations

from typing import Any


def _ranked_hits(result: dict[str, Any], top_k: int) -> list[dict[str, Any]]:
    if "hits" in result:
        rows = result["hits"]
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("Expected a list of retrieval hits")
        return [dict(row, rank=rank) for rank, row in enumerate(rows[:top_k], 1)]

    response = result.get("response")
    data = response.get("data") if isinstance(response, dict) else None
    chunks = data.get("chunks") if isinstance(data, dict) else None
    if not isinstance(chunks, list) or any(not isinstance(chunk, dict) for chunk in chunks):
        raise ValueError("RAGFlow retrieval response is missing data.chunks")
    return [
        {
            "rank": rank,
            "document_id": chunk.get("document_id"),
            "document_name": chunk.get("document_keyword"),
            "chunk_id": chunk.get("id"),
            "score": chunk.get("similarity"),
            "content": chunk.get("content"),
        }
        for rank, chunk in enumerate(chunks[:top_k], 1)
    ]


def evaluate_retrieval(
    results: list[dict[str, Any]], expected_sources: dict[str, list[str]], top_k: int
) -> dict[str, Any]:
    """Report Hit@k and MRR@k for questions with at least one labeled source."""
    if type(top_k) is not int or top_k < 1:
        raise ValueError("top_k must be a positive integer")
    evaluated = []
    labeled = matched = failed = empty = 0
    reciprocal_rank_sum = 0.0

    for result in results:
        row = dict(result)
        labels = expected_sources.get(row["question"], [])
        hits = []
        if row["status"] == "success":
            try:
                hits = _ranked_hits(row, top_k)
            except ValueError as exc:
                row.update(status="failed", error_message=str(exc))
        if row["status"] == "success":
            empty += int(not hits)
        else:
            failed += 1
        first_rank = None
        if labels:
            labeled += 1
            for hit in hits:
                if hit.get("document_name") in labels or hit.get("document_id") in labels:
                    first_rank = hit["rank"]
                    matched += 1
                    reciprocal_rank_sum += 1 / first_rank
                    break
        row.update(hits=hits, expected_sources=list(labels), first_relevant_rank=first_rank)
        evaluated.append(row)

    return {
        "summary": {
            "top_k": top_k,
            "query_count": len(results),
            "labeled_query_count": labeled,
            "matched_query_count": matched,
            "failed_query_count": failed,
            "empty_query_count": empty,
            "hit_rate_at_k": matched / labeled if labeled else None,
            "mrr_at_k": reciprocal_rank_sum / labeled if labeled else None,
        },
        "results": evaluated,
    }
