"""会话、消息和请求幂等；相关操作按会话行串行落库。"""
from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from .audio_dsp import AudioError
from .audio_store import get_analysis, transaction
from .auth import db, now


def migrate(settings):
    sql = (Path(__file__).resolve().parents[1] / "migrations/003_chat.sql").read_text(encoding="utf-8")
    with db(settings) as conn, conn.cursor() as cur:
        for statement in sql.split(";"):
            if statement.strip():
                cur.execute(statement)


def create_session(settings, user_id, title="新会话", analysis_id=None):
    sid, stamp = str(uuid4()), now()
    with transaction(settings) as cur:
        if analysis_id:
            cur.execute(
                "SELECT status FROM audio_analysis WHERE id=%s AND user_id=%s AND status<>'deleted' FOR UPDATE",
                (analysis_id, user_id),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, "分析记录不存在")
            if row["status"] != "success":
                raise HTTPException(409, "仅可关联已完成的分析")
        cur.execute(
            "INSERT INTO sessions(id,user_id,title,analysis_id,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s)",
            (sid, user_id, title, analysis_id, stamp, stamp),
        )
    return sid


def get_session(settings, user_id, session_id):
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM sessions WHERE id=%s AND user_id=%s AND status='active'", (session_id, user_id))
        return cur.fetchone()


def list_sessions(settings, user_id):
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT s.id,s.title,s.analysis_id,s.status,s.created_at,s.updated_at,"
            "CASE WHEN s.analysis_id IS NULL THEN NULL WHEN a.status='success' THEN 'available' "
            "ELSE 'unavailable' END AS analysis_state "
            "FROM sessions s LEFT JOIN audio_analysis a ON a.id=s.analysis_id AND a.user_id=s.user_id "
            "WHERE s.user_id=%s AND s.status='active' ORDER BY s.updated_at DESC",
            (user_id,),
        )
        return cur.fetchall()


def messages(settings, user_id, session_id):
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id,session_id,sequence_no,role,content,answer_type,citations,trace_id,status,created_at "
            "FROM messages WHERE session_id=%s AND user_id=%s ORDER BY sequence_no", (session_id, user_id),
        )
        return [decode_message(row) for row in cur.fetchall()]


def decode_message(row):
    if isinstance(row.get("citations"), str):
        row["citations"] = json.loads(row["citations"])
    return row


def lock_session(cur, user_id, session_id):
    cur.execute(
        "SELECT * FROM sessions WHERE id=%s AND user_id=%s AND status='active' FOR UPDATE", (session_id, user_id),
    )
    row = cur.fetchone()
    if row is None:
        raise HTTPException(404, "会话不存在")
    return row


def reserve(settings, user_id, session_id, request_id, question, requested_analysis):
    with transaction(settings) as cur:
        session = lock_session(cur, user_id, session_id)
        bound = session["analysis_id"]
        if requested_analysis and requested_analysis != bound:
            raise HTTPException(409, "分析与当前会话不匹配")
        summary = None
        if bound:
            try:
                summary = get_analysis(settings, user_id, bound)
            except AudioError as exc:
                raise HTTPException(exc.status, str(exc)) from exc
            if summary["status"] != "success":
                raise HTTPException(409, "分析结果尚不可用")
        cur.execute(
            "SELECT * FROM messages WHERE session_id=%s AND user_id=%s AND request_id=%s ORDER BY sequence_no",
            (session_id, user_id, request_id),
        )
        previous = cur.fetchall()
        if previous:
            if previous[0]["role"] != "user" or previous[0]["content"] != question:
                raise HTTPException(409, "该请求 ID 已用于其他问题")
            if len(previous) > 1 and previous[1]["status"] == "complete":
                return summary, decode_message(previous[1])
            raise HTTPException(409, "该请求已提交，请使用新请求重试或查看历史")
        insert_message(cur, user_id, session_id, request_id, "user", question)
    return summary, None


def insert_message(cur, user_id, session_id, request_id, role, content,
                   result=None, status="complete"):
    result = result or {}
    mid, stamp = str(uuid4()), now()
    cur.execute(
        "SELECT COALESCE(MAX(sequence_no),0)+1 AS n FROM messages WHERE session_id=%s AND user_id=%s",
        (session_id, user_id),
    )
    seq = cur.fetchone()["n"]
    cur.execute(
        "INSERT INTO messages(id,session_id,user_id,sequence_no,role,content,answer_type,citations,"
        "trace_id,status,request_id,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (mid, session_id, user_id, seq, role, content, result.get("answer_type"),
         json.dumps(result.get("citations", []), ensure_ascii=False), result.get("trace_id"),
         status, request_id, stamp, stamp),
    )
    cur.execute("UPDATE sessions SET updated_at=%s WHERE id=%s AND user_id=%s", (stamp, session_id, user_id))
    return mid


def complete(settings, user_id, session_id, request_id, result):
    with transaction(settings) as cur:
        session = lock_session(cur, user_id, session_id)
        cur.execute("SELECT status FROM messages WHERE session_id=%s AND user_id=%s AND request_id=%s AND role='user'", (session_id,user_id,request_id))
        request = cur.fetchone()
        if request and request['status'] == 'cancelled':
            raise HTTPException(409, "本次请求已取消，结果未写入会话")
        if session["analysis_id"]:
            cur.execute(
                "SELECT id FROM audio_analysis WHERE id=%s AND user_id=%s AND status='success' FOR SHARE",
                (session["analysis_id"], user_id),
            )
            if not cur.fetchone():
                raise HTTPException(404, "分析记录已不可用")
        return insert_message(cur, user_id, session_id, request_id, "assistant", result["answer"], result)


def cancel(settings, user_id, session_id, request_id):
    """取消不承诺强行中断底层推理，但阻止迟到结果入库。"""
    with transaction(settings) as cur:
        lock_session(cur, user_id, session_id)
        cur.execute("SELECT id FROM messages WHERE session_id=%s AND user_id=%s AND request_id=%s AND role='assistant'", (session_id,user_id,request_id))
        if cur.fetchone():
            return  # 已完成的历史消息不回写为取消。
        cur.execute("UPDATE messages SET status='cancelled',updated_at=%s WHERE session_id=%s AND user_id=%s AND request_id=%s AND role='user'", (now(),session_id,user_id,request_id))


def delete_session(settings, user_id, session_id):
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE sessions SET status='deleted',updated_at=%s WHERE id=%s AND user_id=%s AND status='active'",
            (now(), session_id, user_id),
        )
        return cur.rowcount
