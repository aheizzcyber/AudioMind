"""处理 evaluation_runs queued 记录；仅执行本地检索实验，外部 Judge 保持 NOT_RUN。"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from uuid import uuid4

from backend.app.auth import db, now
from backend.app.evaluation_api import DATA_ROOT
from backend.app.settings import Settings
from backend.evaluation.runner import run_local


def run_once(settings: Settings) -> int:
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM evaluation_runs WHERE state='queued' ORDER BY created_at LIMIT 1")
        run = cur.fetchone()
        if not run:
            return 0
        cur.execute("UPDATE evaluation_runs SET state='running',updated_at=%s WHERE id=%s AND state='queued'", (now(), run["id"]))
        if cur.rowcount != 1:
            return 0
    try:
        config = json.loads(run["experiment_config"]) if isinstance(run["experiment_config"], str) else run["experiment_config"]
        dataset_id = run["dataset_id"]
        reports = []
        for experiment_id in config["experiment_ids"]:
            if experiment_id == "EXP01_dense": method, strategy = "dense", "direct"
            elif experiment_id == "EXP01_bm25": method, strategy = "bm25", "direct"
            elif experiment_id == "EXP01_hybrid": method, strategy = "hybrid", "direct"
            elif experiment_id in {"EXP02_hyde", "EXP02_subquery", "EXP02_step_back"}:
                method, strategy = "hybrid", experiment_id.removeprefix("EXP02_")
            else:
                continue
            path = DATA_ROOT / "runs" / f"{run['id']}_{experiment_id}.json"
            reports.append(run_local(DATA_ROOT / f"{dataset_id}.jsonl", split=dataset_id, strategy=strategy, method=method, output=path))
        summary = {"experiments": [{k: x[k] for k in ("strategy", "method", "status_counts", "retrieval", "citation", "latency", "ragas")} for x in reports]}
        report_path = DATA_ROOT / "runs" / f"{run['id']}.json"
        report_path.write_text(json.dumps({"run_id": run["id"], "summary": summary, "experiments": reports}, ensure_ascii=False, indent=2), encoding="utf-8")
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute("UPDATE evaluation_runs SET state='success',result_summary=%s,report_storage_key=%s,updated_at=%s,finished_at=%s WHERE id=%s", (json.dumps(summary, ensure_ascii=False), str(report_path.relative_to(Path(__file__).resolve().parents[1])), now(), now(), run["id"]))
        return 1
    except Exception as exc:
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute("UPDATE evaluation_runs SET state='failed',error_code=%s,updated_at=%s,finished_at=%s WHERE id=%s", (type(exc).__name__, now(), now(), run["id"]))
        raise


if __name__ == "__main__":
    print(run_once(Settings()))
