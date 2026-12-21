"""Phase 09 评估管理 API：只排队真实评估，不生成演示分数。"""
from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .auth import audit, db, now

ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = ROOT / "data" / "evaluation"


def migrate(settings) -> None:
    path = Path(__file__).resolve().parents[1] / "migrations" / "005_evaluation.sql"
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute(path.read_text(encoding="utf-8"))


def create_router(settings, get_current):
    router = APIRouter(prefix="/api/v1")

    def admin(user=Depends(get_current)):
        if user["role"] != "admin":
            raise HTTPException(403, "需要管理员权限")
        return user

    class RunRequest(BaseModel):
        dataset_id: str = Field(pattern="^(dev|test)$")
        experiment_ids: list[str] = Field(min_length=1, max_length=20)
        request_id: UUID

    @router.post("/evaluation/run", status_code=202)
    def enqueue(body: RunRequest, user=Depends(admin)):
        snapshot_path = DATA_ROOT / "snapshot.json"
        if not snapshot_path.exists():
            raise HTTPException(409, "评估集快照不存在")
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        run_id = str(uuid4())
        stamp = now()
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO evaluation_runs(id,owner_id,dataset_id,dataset_hash,snapshot,experiment_config,state,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (run_id, user["id"], body.dataset_id, snapshot["dataset_sha256"], json.dumps(snapshot, ensure_ascii=False),
                 json.dumps({"experiment_ids": body.experiment_ids}, ensure_ascii=False), "queued", stamp, stamp),
            )
        audit(settings, user["id"], "evaluation_enqueue", "evaluation_run", "success", run_id, str(body.request_id))
        return {"data": {"run_id": run_id, "state": "queued"}, "request_id": str(body.request_id)}

    @router.get("/evaluation/runs")
    def runs(limit: int = Query(default=50, ge=1, le=100), user=Depends(admin)):
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT id AS run_id,dataset_id,dataset_hash,state,experiment_config,result_summary,error_code,created_at,updated_at,finished_at FROM evaluation_runs WHERE owner_id=%s ORDER BY created_at DESC LIMIT %s", (user["id"], limit))
            rows = cur.fetchall()
        for row in rows:
            for key in ("experiment_config", "result_summary"):
                if isinstance(row.get(key), str):
                    row[key] = json.loads(row[key])
        return {"data": {"items": rows, "total": len(rows)}, "request_id": str(uuid4())}

    @router.get("/evaluation/artifacts/summary")
    def artifacts(user=Depends(admin)):
        items = []
        for path in sorted((DATA_ROOT / 'runs').glob('*.json')):
            report = json.loads(path.read_text(encoding='utf-8'))
            if 'retrieval' in report:
                items.append({'id':path.stem, **{k:report.get(k) for k in ('split','strategy','method','retrieval','citation','latency','reranker','ragas','status_counts','dataset_hash')}})
        return {'data':{'items':items}, 'request_id':str(uuid4())}

    @router.get("/evaluation/{run_id}")
    def detail(run_id: str, user=Depends(admin)):
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM evaluation_runs WHERE id=%s AND owner_id=%s", (run_id, user["id"]))
            row = cur.fetchone()
        if not row:
            raise HTTPException(404, "评估运行不存在")
        for key in ("snapshot", "experiment_config", "result_summary"):
            if isinstance(row.get(key), str): row[key] = json.loads(row[key])
        return {"data": row, "request_id": str(uuid4())}

    @router.get("/evaluation/{run_id}/report")
    def report(run_id: str, format: str = Query(default="json", pattern="^(json|md|csv)$"), user=Depends(admin)):
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT report_storage_key FROM evaluation_runs WHERE id=%s AND owner_id=%s", (run_id, user["id"]))
            row = cur.fetchone()
        if not row or not row.get("report_storage_key"):
            raise HTTPException(404, "评估报告尚未生成")
        report_path = (ROOT / row["report_storage_key"]).resolve()
        if not report_path.is_relative_to((DATA_ROOT / "runs").resolve()) or report_path.suffix != "." + format or not report_path.exists():
            raise HTTPException(404, "评估报告不存在")
        media = "application/json" if format == "json" else "text/markdown; charset=utf-8" if format == "md" else "text/csv; charset=utf-8"
        return PlainTextResponse(report_path.read_text(encoding="utf-8"), media_type=media)

    return router
