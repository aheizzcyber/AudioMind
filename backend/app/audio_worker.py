"""独立 CPU worker，使用 MySQL 锁保证每个 AudioMind schema 最多一个消费者。"""
from __future__ import annotations

from datetime import timedelta
import hashlib
import json
import logging
import time
from uuid import uuid4

import pymysql

from . import audio_dsp, audio_store
from .auth import db, now
from .settings import Settings

LOG = logging.getLogger(__name__)


def process(cur, settings: Settings, job: dict, token: str) -> None:
    status, error, result, artifacts = "success", None, None, None
    try:
        path = audio_store.storage_path(settings, job["user_id"], job["audio_id"])
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != job["sha256"]:
                raise audio_dsp.unsupported()
        pcm, metadata = audio_dsp.decode(path, settings.max_audio_seconds, settings.audio_ffmpeg_path)
        result, artifacts = audio_dsp.analyze(pcm, metadata, audio_dsp.Params.model_validate_json(job["params"]))
        result["artifacts"] = {
            kind: {"kind": kind, "shape": artifact["shape"], "content_type": "application/json",
                   "authorized_endpoint": f"/api/v1/audio/analysis/{job['id']}/artifacts/{kind}"}
            for kind, artifact in artifacts.items()
        }
        result = json.dumps(result, allow_nan=False, separators=(",", ":"))
        artifacts = json.dumps(artifacts, allow_nan=False, separators=(",", ":"))
    except audio_dsp.AudioError as exc:
        status, error = "failed", exc.code
    except Exception:
        status, error = "failed", "ANALYSIS_FAILED"
    if error:
        LOG.warning("音频分析失败 %s (%s)", job["id"], error)
        result = artifacts = None
    cur.execute(
        "UPDATE audio_analysis SET status=%s,error_code=%s,result=%s,artifacts=%s,updated_at=%s,worker_token=NULL "
        "WHERE id=%s AND worker_token=%s AND status='running'",
        (status, error, result, artifacts, now(), job["id"], token),
    )


def cleanup(cur, settings: Settings) -> None:
    stamp = now()
    cur.execute(
        "SELECT id,user_id,state FROM audio_files "
        "WHERE (state='deleting' AND updated_at<=%s) OR (state='uploading' AND updated_at<%s) "
        "ORDER BY updated_at LIMIT 10", (stamp, stamp - timedelta(minutes=15)),
    )
    for row in cur.fetchall():
        owner, key = row["user_id"], row["id"]
        try:
            if row["state"] == "uploading":
                audio_store.abandon_upload(settings, owner, key)
                continue
            audio_store.storage_path(settings, owner, key).unlink(missing_ok=True)
        except (OSError, audio_dsp.AudioError):
            LOG.warning("音频清理待重试 %s", key)
            cur.execute("UPDATE audio_files SET updated_at=%s WHERE id=%s AND state=%s",
                        (stamp + timedelta(minutes=1), key, row["state"]))
            continue
        cur.execute("UPDATE audio_files SET state='deleted',updated_at=%s WHERE id=%s AND state='deleting'",
                    (stamp, key))


def tick(cur, settings: Settings) -> bool:
    cleanup(cur, settings)
    cur.execute(
        "SELECT a.id,a.user_id,a.audio_id,a.params,f.sha256 FROM audio_analysis a "
        "JOIN audio_files f ON f.id=a.audio_id AND f.user_id=a.user_id "
        "WHERE a.status='queued' AND f.state='ready' ORDER BY a.created_at,a.id LIMIT 1",
    )
    job = cur.fetchone()
    if not job:
        return False
    token = str(uuid4())
    cur.execute(
        "UPDATE audio_analysis SET status='running',worker_token=%s,updated_at=%s WHERE id=%s AND status='queued'",
        (token, now(), job["id"]),
    )
    if cur.rowcount:
        process(cur, settings, job, token)
    return True


def run(settings: Settings) -> None:
    import torch

    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    lock = audio_store.worker_lock_name(settings)
    while True:
        try:
            with db(settings) as conn, conn.cursor() as cur:
                cur.execute("SELECT GET_LOCK(%s, 3) AS acquired", (lock,))
                if cur.fetchone()["acquired"] != 1:
                    continue
                # 上一个连接已释放锁，遗留 running 任务由其新请求显式重算。
                cur.execute(
                    "UPDATE audio_analysis SET status='failed',error_code='INTERRUPTED',worker_token=NULL,updated_at=%s "
                    "WHERE status='running'", (now(),),
                )
                LOG.info("Audio Lab worker 已就绪")
                while True:
                    if not tick(cur, settings):
                        time.sleep(0.75)
        except pymysql.MySQLError as exc:
            LOG.warning("Audio Lab worker 等待数据库恢复 (%s)", type(exc).__name__)
            time.sleep(3)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        run(Settings())
    except KeyboardInterrupt:
        pass
