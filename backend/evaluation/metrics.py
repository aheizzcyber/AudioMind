"""不依赖外部 Judge 的可复现工程指标；RAGAS 仅通过显式适配器运行。"""
from __future__ import annotations

from typing import Any


def retrieval_metrics(rows: list[dict[str, Any]], *, k: int) -> dict[str, float | None]:
    answerable = [row for row in rows if row.get("status") not in {"NOT_RUN", "BLOCKED"} and row.get("answerable") and row.get("reference_parent_ids")]
    if not answerable:
        return {"hit_rate_at_k": None, "recall_at_k": None, "mrr_at_k": None, "sample_count": 0}
    hits = recalls = mrrs = 0.0
    for row in answerable:
        refs = set(row["reference_parent_ids"])
        ranked = list(dict.fromkeys(row.get("retrieved_parent_ids", [])))[:k]
        overlap = refs & set(ranked)
        hits += bool(overlap)
        recalls += len(overlap) / len(refs)
        mrrs += next((1 / rank for rank, pid in enumerate(ranked, 1) if pid in refs), 0.0)
    n = len(answerable)
    return {"hit_rate_at_k": hits / n, "recall_at_k": recalls / n, "mrr_at_k": mrrs / n, "sample_count": n}


def citation_accuracy(rows: list[dict[str, Any]]) -> dict[str, float | int | None]:
    checked = correct = 0
    for row in rows:
        refs = set(row.get("retrieved_parent_ids", []))
        for citation in row.get("citations", []):
            checked += 1
            if citation.get("parent_chunk_id") in refs and citation.get("document_id") in row.get("reference_document_ids", []):
                correct += 1
    return {"value": (correct / checked) if checked else None, "checked": checked}


def latency_metrics(rows: list[dict[str, Any]]) -> dict[str, float | int | None]:
    values = sorted(float(row["latency_ms"]) for row in rows if row.get("latency_ms") is not None)
    if not values:
        return {"count": 0, "p50_ms": None, "p95_ms": None}
    def percentile(q: float) -> float:
        index = min(len(values) - 1, max(0, round((len(values) - 1) * q)))
        return values[index]
    return {"count": len(values), "p50_ms": percentile(.50), "p95_ms": percentile(.95)}


def ragas_status() -> dict[str, Any]:
    try:
        import ragas  # type: ignore
    except ImportError:
        return {"status": "NOT_RUN", "reason": "ragas 未安装；且当前外部 Judge 授权未满足"}
    return {"status": "NOT_RUN", "reason": "外部 Judge 传输授权未满足", "version": getattr(ragas, "__version__", "unknown")}
