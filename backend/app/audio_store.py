"""文件状态、所有权和持久任务。数据库只保存服务端生成的 UUID 与有限结果。"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import stat
from uuid import UUID, uuid4

from . import audio_dsp
from .audio_dsp import AudioError, Params
from .auth import db, now
from .settings import Settings


def migrate(settings: Settings) -> None:
    path = Path(__file__).resolve().parents[1] / "migrations" / "004_audio_lab.sql"
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT GET_LOCK(%s, 20) AS acquired", (worker_lock_name(settings) + "_ddl",))
        if cur.fetchone()["acquired"] != 1:
            raise RuntimeError("Audio Lab 迁移锁不可用")
        for statement in path.read_text(encoding="utf-8").split(";"):
            if statement.strip():
                cur.execute(statement)
        cur.execute("SHOW INDEX FROM messages WHERE Key_name='uq_message_request'")
        if cur.fetchone():
            # Phase 06 的唯一键会拒绝同一请求的第二条（assistant）消息。
            cur.execute(
                "ALTER TABLE messages DROP INDEX uq_message_request, "
                "ADD KEY ix_messages_owner_request (user_id,request_id), "
                "ADD UNIQUE KEY uq_message_session_request_role (session_id,request_id,role)"
            )


def missing() -> AudioError:
    return AudioError(404, "NOT_FOUND", "找不到该音频或分析记录")


@contextmanager
def transaction(settings: Settings):
    with db(settings) as conn, conn.cursor() as cur:
        conn.begin()
        try:
            yield cur
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def storage_path(settings: Settings, owner: str, key: str, *, temporary=False) -> Path:
    root = settings.private_audio_root.absolute()
    folder = root / str(UUID(owner))
    path = folder / (str(UUID(key)) + (".part" if temporary else ".audio"))
    for candidate in (root, folder, path):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if candidate.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise AudioError(503, "STORAGE_UNAVAILABLE", "私有音频存储不可用")
    if not path.resolve().is_relative_to(root.resolve()) or path.resolve().parent != folder.resolve():
        raise AudioError(503, "STORAGE_UNAVAILABLE", "私有音频存储不可用")
    return path


def begin_upload(settings: Settings, owner: str) -> str:
    key, stamp = str(uuid4()), now()
    with transaction(settings) as cur:
        cur.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (owner,))
        cur.execute("SELECT COUNT(*) AS total FROM audio_files WHERE user_id=%s AND state<>'deleted'", (owner,))
        if cur.fetchone()["total"] >= settings.audio_max_files_per_user:
            raise AudioError(429, "AUDIO_QUOTA", "已达到个人音频文件上限")
        cur.execute(
            "INSERT INTO audio_files(id,user_id,original_name,state,created_at,updated_at) "
            "VALUES(%s,%s,'','uploading',%s,%s)", (key, owner, stamp, stamp),
        )
    return key


def finalize_upload(settings: Settings, owner: str, key: str, filename: str, sha: str) -> dict:
    tmp = storage_path(settings, owner, key, temporary=True)
    _, metadata = audio_dsp.decode(tmp, settings.max_audio_seconds, settings.audio_ffmpeg_path)
    path = storage_path(settings, owner, key)
    tmp.replace(path)
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE audio_files SET state='ready',original_name=%s,metadata=%s,sha256=%s,updated_at=%s "
            "WHERE user_id=%s AND id=%s AND state='uploading'",
            (filename, json.dumps(metadata), sha, now(), owner, key),
        )
        if cur.rowcount != 1:
            raise missing()
    return {"audio_id": key, "original_name": filename, "metadata": metadata}


def abandon_upload(settings: Settings, owner: str, key: str) -> None:
    # 清理前锁定状态，提交结果丢失时保留可能已成功发布的上传。
    with transaction(settings) as cur:
        cur.execute("SELECT state FROM audio_files WHERE user_id=%s AND id=%s FOR UPDATE", (owner, key))
        row = cur.fetchone()
        if row and row["state"] == "uploading":
            for temporary in (True, False):
                storage_path(settings, owner, key, temporary=temporary).unlink(missing_ok=True)
            cur.execute("DELETE FROM audio_files WHERE user_id=%s AND id=%s", (owner, key))


def file_data(row: dict) -> dict:
    return {"audio_id": row["id"], "original_name": row["original_name"],
            "created_at": row["created_at"], "metadata": json.loads(row["metadata"])}


def get_file(settings: Settings, owner: str, key: str) -> dict:
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM audio_files WHERE user_id=%s AND id=%s AND state='ready'", (owner, key))
        row = cur.fetchone()
    if row is None:
        raise missing()
    return file_data(row)


def list_files(settings: Settings, owner: str, page: int, size: int) -> tuple[list[dict], int]:
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS total FROM audio_files WHERE user_id=%s AND state='ready'", (owner,))
        total = cur.fetchone()["total"]
        cur.execute(
            "SELECT * FROM audio_files WHERE user_id=%s AND state='ready' "
            "ORDER BY created_at DESC,id LIMIT %s OFFSET %s", (owner, size, (page - 1) * size),
        )
        return [file_data(row) for row in cur.fetchall()], total


def queue(settings: Settings, owner: str, key: str, request_id: str, params: Params) -> dict:
    values = params.model_dump()
    with transaction(settings) as cur:
        cur.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (owner,))
        cur.execute("SELECT id FROM audio_files WHERE id=%s AND user_id=%s AND state='ready' FOR UPDATE", (key, owner))
        if not cur.fetchone():
            raise missing()
        cur.execute("SELECT * FROM audio_analysis WHERE user_id=%s AND request_id=%s", (owner, request_id))
        existing = cur.fetchone()
        if existing:
            if existing["audio_id"] != key or json.loads(existing["params"]) != values:
                raise AudioError(409, "CONFLICT", "该请求 ID 已用于其他分析")
            if existing["status"] == "deleted":
                raise missing()
            return analysis_data(existing)
        cur.execute(
            "SELECT COUNT(*) AS total,SUM(status IN ('queued','running')) AS active "
            "FROM audio_analysis WHERE user_id=%s AND status<>'deleted'", (owner,),
        )
        counts = cur.fetchone()
        if counts["total"] >= settings.audio_max_analyses_per_user or (counts["active"] or 0) >= 3:
            raise AudioError(429, "AUDIO_QUOTA", "分析记录或排队任务已达到上限")
        job, analysis, stamp = str(uuid4()), str(uuid4()), now()
        cur.execute(
            "INSERT INTO audio_analysis(id,job_id,audio_id,user_id,request_id,params,status,created_at,updated_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,'queued',%s,%s)",
            (analysis, job, key, owner, request_id, json.dumps(values), stamp, stamp),
        )
    return {"job_id": job, "analysis_id": analysis, "audio_id": key, "status": "queued"}


def analysis_data(row: dict) -> dict:
    data = {"analysis_id": row["id"], "job_id": row["job_id"], "audio_id": row["audio_id"],
            "status": row["status"], "error_code": row["error_code"],
            "created_at": row["created_at"], "updated_at": row["updated_at"]}
    if row.get("result"):
        data.update(json.loads(row["result"]))
    return data


def get_analysis(settings: Settings, owner: str, key: str, *, by_job=False, artifact=None) -> dict:
    clause = "job_id=%s" if by_job else "id=%s"
    projection = "status,artifacts" if artifact else (
        "id,job_id,audio_id,status,error_code,result,created_at,updated_at"
    )
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {projection} FROM audio_analysis WHERE user_id=%s AND {clause} AND status<>'deleted'",
                    (owner, key))
        row = cur.fetchone()
    if row is None:
        raise missing()
    if artifact:
        if row["status"] != "success":
            raise AudioError(409, "ANALYSIS_NOT_READY", "分析结果尚不可用")
        return json.loads(row["artifacts"])[artifact]
    return analysis_data(row)


def list_analyses(settings: Settings, owner: str, page: int, size: int) -> tuple[list[dict], int]:
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS total FROM audio_analysis WHERE user_id=%s AND status<>'deleted'", (owner,))
        total = cur.fetchone()["total"]
        cur.execute(
            "SELECT id,job_id,audio_id,status,error_code,created_at,updated_at FROM audio_analysis "
            "WHERE user_id=%s AND status<>'deleted' ORDER BY created_at DESC,id LIMIT %s OFFSET %s",
            (owner, size, (page - 1) * size),
        )
        return [analysis_data(row) for row in cur.fetchall()], total


def revoke(settings: Settings, owner: str, key: str, *, file=False) -> None:
    with transaction(settings) as cur:
        if file:
            cur.execute(
                "UPDATE audio_files SET state='deleting',metadata=NULL,sha256=NULL,original_name='',updated_at=%s "
                "WHERE user_id=%s AND id=%s AND state='ready'", (now(), owner, key),
            )
            if not cur.rowcount:
                raise missing()
        column = "audio_id" if file else "id"
        cur.execute(
            "UPDATE audio_analysis SET status='deleted',result=NULL,artifacts=NULL,error_code=NULL,worker_token=NULL,updated_at=%s "
            f"WHERE user_id=%s AND {column}=%s AND status<>'deleted'", (now(), owner, key),
        )
        if not file and not cur.rowcount:
            raise missing()


def worker_lock_name(settings: Settings) -> str:
    return "audiomind_audio_" + hashlib.sha256(settings.mysql_database.encode()).hexdigest()[:32]
