"""Phase 09 本地评估运行器：只调用现有检索器，不向外部 LLM 发送正文。"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ..app.rag_engine import RAGEngine, Reranker
from ..app.settings import Settings
from .dataset import load_jsonl, dataset_hash
from .metrics import citation_accuracy, latency_metrics, retrieval_metrics, ragas_status


def run_local(path: Path, *, split: str, strategy: str = "direct", method: str = "hybrid", top_k: int = 5,
              settings: Settings | None = None, output: Path | None = None, rerank: bool = True) -> dict[str, Any]:
    rows = load_jsonl(path)
    engine = RAGEngine(settings or Settings(), reranker=None if rerank else Reranker())
    result_rows: list[dict[str, Any]] = []
    for sample in rows:
        started = time.perf_counter()
        item: dict[str, Any] = {"sample_id": sample["sample_id"], "question": sample["question"], "status": "PASS"}
        if strategy != "direct":
            item.update(status="NOT_RUN", error_code="EXTERNAL_LLM_SOURCE_NOT_ALLOWED", retrieved_parent_ids=[], contexts=[], citations=[])
            result_rows.append(item)
            continue
        try:
            response = engine.run(sample["question"], strategy="direct", category=sample["category"], top_k=top_k, method=method)
            item.update(
                retrieved_parent_ids=[h.get("parent_chunk_id") for h in response["hits"] if h.get("parent_chunk_id")],
                contexts=[{k: c.get(k) for k in ("document_id", "version_id", "parent_id", "section_path", "content", "char_start", "char_end")} for c in response["contexts"]],
                citations=response["citations"], degraded=response["degraded"], degraded_reason=response["degraded_reason"],
                timings_ms=response["timings_ms"], latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        except Exception as exc:
            item.update(status="FAIL", error_code=type(exc).__name__, error_summary=str(exc)[:200], retrieved_parent_ids=[], contexts=[], citations=[], latency_ms=round((time.perf_counter() - started) * 1000, 2))
        result_rows.append(item)
    retrieval = retrieval_metrics([{**sample, **next((r for r in result_rows if r["sample_id"] == sample["sample_id"]), {})} for sample in rows], k=top_k) if strategy == "direct" else {"hit_rate_at_k": None, "recall_at_k": None, "mrr_at_k": None, "sample_count": 0}
    degradation_counts: dict[str, int] = {}
    for row in result_rows:
        reason = row.get("degraded_reason")
        if reason:
            degradation_counts[reason] = degradation_counts.get(reason, 0) + 1
    summary = {
        "split": split, "strategy": strategy, "method": method, "top_k": top_k,
        "dataset_hash": dataset_hash(rows), "sample_count": len(rows),
        "status_counts": {status: sum(row["status"] == status for row in result_rows) for status in ("PASS", "FAIL", "NOT_RUN")},
        "retrieval": retrieval,
        "citation": citation_accuracy([{**sample, **next((r for r in result_rows if r["sample_id"] == sample["sample_id"]), {})} for sample in rows]),
        "latency": latency_metrics(result_rows), "degradation_counts": degradation_counts,
        "reranker": {"status": "NOT_RUN" if strategy != "direct" else ("DISABLED" if not rerank else ("DEGRADED" if any('RERANKER' in key for key in degradation_counts) else "ENABLED")), "load_ms": engine.reranker.load_ms},
        "ragas": ragas_status(), "rows": result_rows,
    }
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
