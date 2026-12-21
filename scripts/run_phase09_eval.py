"""运行 Phase 09 本地检索评估；默认不调用外部 LLM/Judge。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from backend.evaluation.runner import run_local


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--strategy", choices=("direct", "hyde", "subquery", "step_back"), default="direct")
    parser.add_argument("--method", choices=("dense", "bm25", "hybrid"), default="hybrid")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--output", default="")
    parser.add_argument("--no-reranker", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = Path(args.output) if args.output else root / "data" / "evaluation" / "runs" / f"{args.split}_{args.strategy}_{args.method}.json"
    result = run_local(root / "data" / "evaluation" / f"{args.split}.jsonl", split=args.split, strategy=args.strategy, method=args.method, top_k=args.top_k, output=output, rerank=not args.no_reranker)
    print(json.dumps({key: result[key] for key in ("split", "strategy", "method", "sample_count", "status_counts", "retrieval", "citation", "latency", "ragas", "dataset_hash")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
