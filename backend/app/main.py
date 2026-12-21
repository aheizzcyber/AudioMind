from concurrent.futures import ThreadPoolExecutor
import json
from typing import Literal
from uuid import UUID, uuid4

import httpx
import pymysql
import redis
from fastapi import FastAPI, Response, status, HTTPException, Depends, Header, Cookie, Request
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from redis.backoff import NoBackoff
from redis.retry import Retry

from .settings import Settings
from .auth import migrate, db, password_hash, issue_access, issue_refresh, current_user, require_admin, login_allowed, login_succeeded, hash_refresh, now, audit, valid_email
from .rag_engine import RAGEngine
from . import audio_api, audio_store, chat, portal, evaluation_api

ComponentStatus = Literal["ready", "unavailable", "unconfigured", "model_mismatch"]
PROBE_SECONDS = 2


class HealthData(BaseModel):
    liveness: Literal["alive"]
    readiness: Literal["ready", "not_ready"]
    components: dict[str, ComponentStatus]


class HealthResponse(BaseModel):
    data: HealthData
    request_id: str


def mysql_status(settings: Settings) -> ComponentStatus:
    password = settings.mysql_password.get_secret_value()
    if not password:
        return "unconfigured"
    try:
        with pymysql.connect(
            host=settings.mysql_host,
            port=settings.mysql_port,
            database=settings.mysql_database,
            user=settings.mysql_user,
            password=password,
            connect_timeout=PROBE_SECONDS,
            read_timeout=PROBE_SECONDS,
            write_timeout=PROBE_SECONDS,
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                return "ready" if cursor.fetchone() == (1,) else "unavailable"
    except (pymysql.MySQLError, OSError, ValueError):
        return "unavailable"


def redis_status(settings: Settings) -> ComponentStatus:
    try:
        with redis.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=PROBE_SECONDS,
            socket_timeout=PROBE_SECONDS,
            retry=Retry(NoBackoff(), 0),
        ) as client:
            return "ready" if client.ping() is True else "unavailable"
    except (redis.RedisError, OSError, ValueError):
        return "unavailable"


def milvus_status(settings: Settings) -> ComponentStatus:
    if settings.milvus_deployment == 'cloud':
        if not settings.milvus_token.get_secret_value():
            return 'unconfigured'
        client = None
        try:
            from pymilvus import MilvusClient
            client = MilvusClient(uri=settings.milvus_uri,token=settings.milvus_token.get_secret_value(),timeout=PROBE_SECONDS)
            client.list_collections(timeout=PROBE_SECONDS)
            return 'ready'
        except Exception:
            return 'unavailable'
        finally:
            if client is not None:
                try: client.close()
                except Exception: pass
    try:
        reply = httpx.get(settings.milvus_health_url, timeout=PROBE_SECONDS, trust_env=False)
        return "ready" if reply.status_code == 200 and reply.text.strip() == "OK" else "unavailable"
    except (httpx.HTTPError, httpx.InvalidURL):
        return "unavailable"


def ollama_status(settings: Settings) -> ComponentStatus:
    try:
        reply = httpx.get(
            f"{settings.ollama_base_url.rstrip('/')}/api/tags",
            timeout=PROBE_SECONDS,
            trust_env=False,
        )
        reply.raise_for_status()
        payload = reply.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return "unavailable"
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        return "unavailable"

    for model in payload["models"]:
        if not isinstance(model, dict) or model.get("name") != settings.ollama_embed_model:
            continue
        if model.get("digest") != settings.ollama_model_digest:
            return "model_mismatch"
        details = model.get("details")
        if isinstance(details, dict):
            dimension = details.get("embedding_length")
            if dimension is not None and dimension != settings.embedding_dim:
                return "model_mismatch"
        return "ready"
    return "model_mismatch"


def create_app(settings: Settings | None = None) -> FastAPI:
    runtime = settings if settings is not None else Settings()
    rag = RAGEngine(runtime)
    app = FastAPI(title="AudioMind", version="1.0.0")
    @app.exception_handler(pymysql.MySQLError)
    async def mysql_exception_handler(request: Request, exc: pymysql.MySQLError):
        # 对外只返回可操作的中文错误，详细异常仅进入脱敏后的服务端日志。
        import logging
        logging.getLogger("audiomind").exception("MySQL request failure: %s", type(exc).__name__)
        return JSONResponse(status_code=503, content={"detail": "数据库暂不可用，请稍后重试"})
    app.add_middleware(CORSMiddleware, allow_origins=[runtime.frontend_origin], allow_credentials=True, allow_methods=["GET","POST","PATCH","DELETE"], allow_headers=["Authorization","Content-Type","X-CSRF-Token"])

    class RegisterRequest(BaseModel):
        username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_\u4e00-\u9fff-]+$")
        email: str = Field(min_length=3, max_length=254)
        password: str = Field(min_length=12, max_length=128)
    class LoginRequest(BaseModel):
        identifier: str = Field(min_length=1, max_length=254)
        password: str = Field(min_length=1, max_length=128)
    class UserOut(BaseModel):
        id: str; username: str; email: str; role: str; status: str
    def get_current(authorization: str | None = Header(default=None)):
        return current_user(runtime, authorization)
    def check_csrf(refresh_token: str | None, csrf_token: str | None, origin: str | None):
        if origin != runtime.frontend_origin or not refresh_token or not csrf_token:
            audit(runtime,None,"csrf_rejected","refresh_session","rejected")
            raise HTTPException(403, "CSRF 校验失败")
        with db(runtime) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT csrf_token_hash,revoked_at,expires_at FROM refresh_sessions WHERE token_hash=%s", (hash_refresh(refresh_token),)); row=cur.fetchone()
        if not row or row["revoked_at"] or row["expires_at"] < now() or row["csrf_token_hash"] != hash_refresh(csrf_token):
            audit(runtime,None,"refresh_replay","refresh_session","rejected"); raise HTTPException(403,"CSRF 校验失败")

    @app.on_event("startup")
    def auth_migration():
        if runtime.mysql_password.get_secret_value():
            try:
                migrate(runtime)
                chat.migrate(runtime)
                audio_store.migrate(runtime)
                evaluation_api.migrate(runtime)
            except pymysql.MySQLError:
                # 保持进程存活，让健康接口和业务接口如实返回 not_ready/503，
                # 而不是让前端收到 Uvicorn 的纯文本 Internal Server Error。
                import logging
                logging.getLogger("audiomind").exception("Startup migrations deferred: MySQL unavailable")

    app.include_router(audio_api.create_router(runtime, get_current))
    app.include_router(portal.create_router(runtime, get_current))
    app.include_router(evaluation_api.create_router(runtime, get_current))

    @app.post("/api/v1/auth/register", status_code=201)
    def register(body: RegisterRequest):
        user_id=str(uuid4())
        if not valid_email(body.email): raise HTTPException(422,"邮箱格式不合法")
        try:
            with db(runtime) as conn:
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO users(id,username,email,password_hash,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s)", (user_id,body.username,body.email.lower(),password_hash.hash(body.password),now(),now()))
                    cur.execute("SELECT id,username,email,role,status FROM users WHERE id=%s", (user_id,)); user=cur.fetchone()
        except pymysql.IntegrityError:
            audit(runtime,None,"register","user","rejected")
            raise HTTPException(409,"用户名或邮箱已存在")
        except pymysql.MySQLError as exc:
            raise HTTPException(503, "数据库暂不可用，请稍后重试") from exc
        audit(runtime,user_id,"register","user","success",user_id)
        return {"data": user, "request_id": str(uuid4())}

    @app.post("/api/v1/auth/login")
    def login(body: LoginRequest, response: Response):
        if not login_allowed(runtime, body.identifier):
            audit(runtime,None,"login","user","rate_limited"); raise HTTPException(429,"登录尝试过于频繁")
        try:
            with db(runtime) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM users WHERE username=%s OR email=%s", (body.identifier,body.identifier.lower())); user=cur.fetchone()
        except pymysql.MySQLError as exc:
            raise HTTPException(503, "数据库暂不可用，请稍后重试") from exc
        if not user or user["status"] != "active" or not password_hash.verify(body.password,user["password_hash"]):
            audit(runtime,None,"login","user","rejected"); raise HTTPException(401,"凭据无效")
        access=issue_access(runtime,user); refresh,session_id,csrf=issue_refresh(runtime,user["id"]); response.set_cookie("refresh_token",refresh,httponly=True,samesite="lax",secure=runtime.cookie_secure,path="/api/v1/auth"); response.set_cookie("csrf_token",csrf,httponly=False,samesite="lax",secure=runtime.cookie_secure,path="/")
        login_succeeded(runtime, body.identifier)
        audit(runtime,user["id"],"login","user","success",user["id"])
        return {"data":{"access_token":access,"token_type":"bearer","expires_in":runtime.access_ttl_minutes*60,"user":{k:user[k] for k in ("id","username","email","role","status")},"refresh_session_id":session_id},"request_id":str(uuid4())}

    @app.get("/api/v1/auth/me")
    def me(user=Depends(get_current)):
        return {"data": user, "request_id": str(uuid4())}

    @app.post("/api/v1/auth/refresh")
    def refresh(response: Response, refresh_token: str | None = Cookie(default=None), csrf_token: str | None = Cookie(default=None), x_csrf_token: str | None = Header(default=None), origin: str | None = Header(default=None)):
        check_csrf(refresh_token, x_csrf_token, origin)
        if not refresh_token: raise HTTPException(401, "刷新凭据缺失")
        with db(runtime) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM refresh_sessions WHERE token_hash=%s", (hash_refresh(refresh_token),)); session=cur.fetchone()
                if not session or session["revoked_at"] or session["expires_at"] < now(): raise HTTPException(401,"刷新凭据无效")
                # 条件更新认领旧会话，防止多个标签页并发轮换出多个有效后继。
                cur.execute("UPDATE refresh_sessions SET revoked_at=%s WHERE id=%s AND revoked_at IS NULL", (now(),session["id"]))
                if cur.rowcount != 1: raise HTTPException(401,"刷新凭据已被使用")
                cur.execute("SELECT id,username,email,role,status,auth_version FROM users WHERE id=%s",(session["user_id"],)); user=cur.fetchone()
        if not user or user["status"] != "active": raise HTTPException(401,"账号不可用")
        token, _, csrf = issue_refresh(runtime,user["id"],session["family_id"]); response.set_cookie("refresh_token",token,httponly=True,samesite="lax",secure=runtime.cookie_secure,path="/api/v1/auth"); response.set_cookie("csrf_token",csrf,httponly=False,samesite="lax",secure=runtime.cookie_secure,path="/"); audit(runtime,user["id"],"refresh_rotate","refresh_session","success",session["id"])
        return {"data":{"access_token":issue_access(runtime,user),"token_type":"bearer","expires_in":runtime.access_ttl_minutes*60},"request_id":str(uuid4())}

    @app.post("/api/v1/auth/logout", status_code=204)
    def logout(response: Response, refresh_token: str | None = Cookie(default=None), csrf_token: str | None = Cookie(default=None), x_csrf_token: str | None = Header(default=None), origin: str | None = Header(default=None)):
        check_csrf(refresh_token, x_csrf_token, origin)
        if refresh_token:
            with db(runtime) as conn:
                with conn.cursor() as cur: cur.execute("UPDATE refresh_sessions SET revoked_at=%s WHERE token_hash=%s",(now(),hash_refresh(refresh_token)))
            audit(runtime,None,"logout","refresh_session","success")
        response.delete_cookie("refresh_token",path="/api/v1/auth")
        response.delete_cookie("csrf_token",path="/")

    @app.post("/api/v1/auth/change-password", status_code=204)
    def change_password(body: dict, user=Depends(get_current)):
        old, new = body.get("old_password"), body.get("new_password")
        if not isinstance(old,str) or not isinstance(new,str) or len(new)<12: raise HTTPException(422,"密码不符合要求")
        with db(runtime) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT password_hash FROM users WHERE id=%s",(user["id"],)); row=cur.fetchone()
                if not password_hash.verify(old,row["password_hash"]): raise HTTPException(401,"旧密码错误")
                cur.execute("UPDATE users SET password_hash=%s,auth_version=auth_version+1,updated_at=%s WHERE id=%s",(password_hash.hash(new),now(),user["id"]))
                cur.execute("UPDATE refresh_sessions SET revoked_at=%s WHERE user_id=%s AND revoked_at IS NULL",(now(),user["id"]))
        audit(runtime,user["id"],"change_password","user","success",user["id"])

    @app.get("/api/v1/admin/ping")
    def admin_ping(user=Depends(get_current)):
        if user["role"] != "admin":
            audit(runtime,user["id"],"permission_denied","admin","rejected",user["id"])
            raise HTTPException(403,"需要管理员权限")
        return {"data":{"admin":True},"request_id":str(uuid4())}

    class RetrievalDebugRequest(BaseModel):
        question: str = Field(min_length=1, max_length=4000)
        category: str | None = Field(default=None, max_length=64)
        strategy: Literal["direct", "hyde", "subquery", "step_back"] = "direct"
        method: Literal["hybrid", "dense", "bm25"] = "hybrid"
        top_k: int = Field(default=20, ge=1, le=50)

    @app.post("/api/v1/retrieval/debug")
    def retrieval_debug(body: RetrievalDebugRequest, user=Depends(get_current)):
        if user["role"] != "admin":
            audit(runtime, user["id"], "permission_denied", "retrieval_debug", "rejected", user["id"])
            raise HTTPException(403, "需要管理员权限")
        try:
            result = rag.run(body.question.strip(), strategy=body.strategy, category=body.category, top_k=body.top_k, method=body.method)
        except Exception as exc:
            raise HTTPException(503, "INDEX_UNAVAILABLE") from exc
        return {"data": {"ranks": result["hits"], "contexts": result["contexts"], "citations": result["citations"], "timings_ms": result["timings_ms"], "degraded": result["degraded"], "degraded_reason": result["degraded_reason"], "trace_id": result["trace_id"], "strategy": result["strategy"]}, "request_id": str(uuid4())}

    class SessionRequest(BaseModel):
        title: str = Field(default="新会话", min_length=1, max_length=255)
        analysis_id: UUID | None = None
    class ChatRequest(BaseModel):
        request_id: UUID
        session_id: UUID
        analysis_id: UUID | None = None
        question: str = Field(min_length=1, max_length=4000)
        category: str | None = None
        strategy: Literal["auto", "direct", "hyde", "subquery", "step_back"] = "auto"

    @app.post("/api/v1/sessions", status_code=201)
    def create_session(body: SessionRequest, user=Depends(get_current)):
        analysis_id = str(body.analysis_id) if body.analysis_id else None
        sid = chat.create_session(runtime, user["id"], body.title, analysis_id)
        return {"data": {"session_id": sid, "title": body.title, "analysis_id": analysis_id}, "request_id": str(uuid4())}

    @app.get("/api/v1/sessions")
    def get_sessions(user=Depends(get_current)):
        rows=chat.list_sessions(runtime,user['id']); return {"data":{"items":rows,"total":len(rows),"page":1,"page_size":len(rows)},"request_id":str(uuid4())}

    @app.get("/api/v1/sessions/{session_id}/messages")
    def get_messages(session_id: str, user=Depends(get_current)):
        if not chat.get_session(runtime,user['id'],session_id): raise HTTPException(404,"会话不存在")
        return {"data":{"items":chat.messages(runtime,user['id'],session_id)},"request_id":str(uuid4())}

    @app.delete("/api/v1/sessions/{session_id}", status_code=204)
    def remove_session(session_id: str, user=Depends(get_current)):
        if not chat.delete_session(runtime,user['id'],session_id): raise HTTPException(404,"会话不存在")

    @app.patch("/api/v1/sessions/{session_id}")
    def rename_session(session_id: str, body: SessionRequest, user=Depends(get_current)):
        with db(runtime) as conn, conn.cursor() as cur:
            cur.execute("UPDATE sessions SET title=%s,updated_at=%s WHERE id=%s AND user_id=%s AND status='active'", (body.title,now(),session_id,user['id']))
            if not cur.rowcount: raise HTTPException(404,"会话不存在")
        return {"data":{"title":body.title},"request_id":str(uuid4())}

    @app.post("/api/v1/sessions/{session_id}/requests/{request_id}/cancel", status_code=204)
    def cancel_request(session_id: str, request_id: str, user=Depends(get_current)):
        chat.cancel(runtime, user['id'], session_id, request_id)

    def prepare_chat(body: ChatRequest, user: dict):
        if body.strategy not in ("auto", "direct") and user["role"] != "admin":
            raise HTTPException(403, "增强策略请使用管理员检索调试")
        question = body.question.strip()
        if not question:
            raise HTTPException(422, "请输入问题")
        return question, *chat.reserve(
            runtime, user["id"], str(body.session_id), str(body.request_id), question,
            str(body.analysis_id) if body.analysis_id else None,
        )

    def finish_chat(body: ChatRequest, user: dict, question: str, summary: dict | None, old: dict | None):
        if old:
            return {"message_id": old["id"], "session_id": str(body.session_id),
                    "answer": old["content"], "answer_type": old["answer_type"],
                    "citations": old["citations"], "trace_id": old["trace_id"],
                    "degraded": False, "analysis_id": summary["analysis_id"] if summary else None}
        if summary:
            result = rag.answer_audio(question, summary)
        else:
            strategy = "direct" if body.strategy == "auto" else body.strategy
            result = rag.answer(question, strategy=strategy, category=body.category)
        mid = chat.complete(runtime, user["id"], str(body.session_id), str(body.request_id), result)
        return {"message_id": mid, "session_id": str(body.session_id), **result}

    @app.post("/api/v1/chat")
    def chat_answer(body: ChatRequest, user=Depends(get_current)):
        result = finish_chat(body, user, *prepare_chat(body, user))
        fields = ("message_id", "session_id", "answer", "answer_type", "citations", "trace_id",
                  "degraded", "degraded_reason", "analysis_id", "usage")
        return {"data": {key: result.get(key) for key in fields}, "request_id": str(body.request_id)}

    @app.post("/api/v1/chat/stream")
    def chat_stream(body: ChatRequest, user=Depends(get_current)):
        prepared = prepare_chat(body, user)

        def events():
            request_id = str(body.request_id)
            seq = 0

            def event(name, data):
                nonlocal seq
                seq += 1
                data = {"request_id": request_id, "seq": seq, **data}
                return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

            yield event("start", {})
            try:
                if not prepared[2]:
                    yield event("status", {"stage": "audio_analysis" if prepared[1] else "retrieve"})
                result = finish_chat(body, user, *prepared)
                yield event("delta", {"text": result["answer"]})
                yield event("citations", {"items": result["citations"]})
                fields = ("message_id", "trace_id", "answer_type", "degraded", "degraded_reason", "analysis_id")
                yield event("done", {key: result.get(key) for key in fields})
            except HTTPException as exc:
                yield event("error", {"code": "CONFLICT", "message": str(exc.detail), "retryable": False})
            except Exception:
                yield event("error", {"code": "INTERNAL_ERROR", "message": "生成失败", "retryable": True})

        return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/health/live")
    def live() -> dict:
        return {"data": {"liveness": "alive"}, "request_id": str(uuid4())}

    @app.get("/api/v1/health", responses={503: {"model": HealthResponse}})
    def health(response: Response) -> HealthResponse:
        checks = {
            "mysql": mysql_status,
            "redis": redis_status,
            "milvus": milvus_status,
            "ollama": ollama_status,
        }
        # 并行探测独立依赖，避免多个连接超时顺序累加。
        with ThreadPoolExecutor(max_workers=len(checks)) as executor:
            probes = {name: executor.submit(check, runtime) for name, check in checks.items()}
            components = {name: probe.result() for name, probe in probes.items()}
        ready = all(result == "ready" for result in components.values())
        response.status_code = status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE
        response.headers["Cache-Control"] = "no-store"
        return HealthResponse(
            data=HealthData(liveness="alive", readiness="ready" if ready else "not_ready", components=components),
            request_id=str(uuid4()),
        )

    return app


app = create_app()
