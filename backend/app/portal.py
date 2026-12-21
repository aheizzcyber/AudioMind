"""Phase 08 工作台接口：仅暴露发布资料及脱敏管理数据，不暴露私人会话。"""
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .auth import audit, db, now


def create_router(settings, get_current):
    router = APIRouter(prefix="/api/v1")

    def admin(user=Depends(get_current)):
        if user["role"] != "admin":
            raise HTTPException(403, "需要管理员权限")
        return user

    def result(items):
        return {"data": {"items": items, "total": len(items)}, "request_id": str(uuid4())}

    @router.get("/knowledge/documents")
    def documents(q: str = Query(default="", max_length=100), category: str = "", user=Depends(get_current)):
        # 正式资源库只显示已批准、有效版本；开发候选索引不等于发布。
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT d.id AS document_id,d.source_id,d.category,v.id AS version_id,v.title,v.version,v.license,v.source_url "
                        "FROM documents d JOIN document_versions v ON v.id=d.active_version_id "
                        "WHERE d.deleted_at IS NULL AND v.review_status='approved' AND v.title LIKE %s "
                        "AND (%s='' OR d.category=%s) ORDER BY v.title LIMIT 100", (f"%{q}%", category, category))
            return result(cur.fetchall())

    @router.get("/admin/knowledge")
    def knowledge(user=Depends(admin)):
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT d.id AS document_id,d.source_id,d.category,v.id AS version_id,v.title,v.version,v.license,v.source_url,v.review_status,v.state "
                        "FROM documents d JOIN document_versions v ON v.id=d.active_version_id WHERE d.deleted_at IS NULL ORDER BY d.source_id,v.title")
            return result(cur.fetchall())

    @router.get("/admin/users")
    def users(user=Depends(admin)):
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT id,username,email,role,status,created_at FROM users ORDER BY created_at DESC LIMIT 200")
            return result(cur.fetchall())

    class UserStatus(BaseModel):
        status: str = Field(pattern="^(active|disabled)$")
        reason: str = Field(min_length=2, max_length=200)

    @router.patch("/admin/users/{user_id}/status")
    def user_status(user_id: str, body: UserStatus, user=Depends(admin)):
        if user_id == user["id"]:
            raise HTTPException(409, "不能修改自己的账号状态")
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT role FROM users WHERE id=%s", (user_id,))
            target = cur.fetchone()
            if not target:
                raise HTTPException(404, "账号不存在")
            if target["role"] == "admin":
                raise HTTPException(409, "管理员状态须通过受控维护流程变更")
            cur.execute("UPDATE users SET status=%s,auth_version=auth_version+1,updated_at=%s WHERE id=%s", (body.status, now(), user_id))
            cur.execute("UPDATE refresh_sessions SET revoked_at=%s WHERE user_id=%s AND revoked_at IS NULL", (now(), user_id))
        # 理由参与校验但不任意写日志，避免其中混入私人正文或密钥。
        audit(settings, user["id"], "user_status_" + body.status, "user", "success", user_id)
        return {"data": {"status": body.status}, "request_id": str(uuid4())}

    @router.get("/admin/jobs")
    def jobs(user=Depends(admin)):
        with db(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT import_run_id,status,parent_count,child_count,error_code,updated_at FROM import_runs ORDER BY updated_at DESC LIMIT 100")
            runs = cur.fetchall()
            cur.execute("SELECT action,resource_type,outcome,request_id,created_at FROM audit_logs ORDER BY created_at DESC LIMIT 100")
            logs = cur.fetchall()
        return {"data": {"runs": runs, "logs": logs}, "request_id": str(uuid4())}

    return router
