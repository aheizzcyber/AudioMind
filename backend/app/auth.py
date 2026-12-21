from __future__ import annotations

import hashlib
import secrets
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import jwt
import pymysql
import redis
from fastapi import Depends, Header, HTTPException, status
from pwdlib import PasswordHash

from .settings import Settings

password_hash = PasswordHash.recommended()
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}$")

def valid_email(value: str) -> bool:
    return bool(EMAIL_PATTERN.fullmatch(value.strip().lower()))


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def db(settings: Settings):
    return pymysql.connect(host=settings.mysql_host, port=settings.mysql_port,
        database=settings.mysql_database, user=settings.mysql_user,
        password=settings.mysql_password.get_secret_value(), autocommit=True,
        cursorclass=pymysql.cursors.DictCursor)


def migrate(settings: Settings) -> None:
    statements = [
        "CREATE TABLE IF NOT EXISTS users (id CHAR(36) PRIMARY KEY, username VARCHAR(64) NOT NULL UNIQUE, email VARCHAR(254) NOT NULL UNIQUE, password_hash VARCHAR(255) NOT NULL, role ENUM('user','admin') NOT NULL DEFAULT 'user', status ENUM('active','disabled') NOT NULL DEFAULT 'active', auth_version INT NOT NULL DEFAULT 1, created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
        "CREATE TABLE IF NOT EXISTS refresh_sessions (id CHAR(36) PRIMARY KEY, user_id CHAR(36) NOT NULL, family_id CHAR(36) NOT NULL, token_hash CHAR(64) NOT NULL UNIQUE, csrf_token_hash CHAR(64) NOT NULL, expires_at DATETIME(6) NOT NULL, revoked_at DATETIME(6) NULL, replaced_by_id CHAR(36) NULL, created_at DATETIME(6) NOT NULL, CONSTRAINT fk_refresh_user FOREIGN KEY(user_id) REFERENCES users(id), INDEX ix_refresh_family(family_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
        "CREATE TABLE IF NOT EXISTS audit_logs (id CHAR(36) PRIMARY KEY, actor_id CHAR(36) NULL, action VARCHAR(64) NOT NULL, resource_type VARCHAR(64) NOT NULL, resource_id VARCHAR(64) NULL, outcome VARCHAR(32) NOT NULL, request_id CHAR(36) NULL, created_at DATETIME(6) NOT NULL, INDEX ix_audit_actor(actor_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    ]
    with db(settings) as conn:
        with conn.cursor() as cur:
            for statement in statements:
                try: cur.execute(statement)
                except pymysql.err.OperationalError as exc:
                    if "Duplicate column" in str(exc): continue
                    raise
            try: cur.execute("ALTER TABLE refresh_sessions ADD COLUMN csrf_token_hash CHAR(64) NULL")
            except pymysql.err.OperationalError as exc:
                if "Duplicate column" not in str(exc): raise
            try: cur.execute("ALTER TABLE audit_logs ADD COLUMN request_id CHAR(36) NULL")
            except pymysql.err.OperationalError as exc:
                if "Duplicate column" not in str(exc): raise


def issue_access(settings: Settings, user: dict[str, Any]) -> str:
    issued = datetime.now(timezone.utc)
    payload = {"sub": user["id"], "role": user["role"], "ver": user["auth_version"],
               "jti": str(uuid4()), "iss": settings.jwt_issuer, "aud": settings.jwt_audience,
               "iat": issued, "exp": issued + timedelta(minutes=settings.access_ttl_minutes)}
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm="HS256")


def hash_refresh(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_refresh(settings: Settings, user_id: str, family_id: str | None = None) -> tuple[str, str, str]:
    token = secrets.token_urlsafe(48); csrf = secrets.token_urlsafe(32); session_id = str(uuid4()); family = family_id or str(uuid4())
    with db(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO refresh_sessions(id,user_id,family_id,token_hash,csrf_token_hash,expires_at,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s)", (session_id,user_id,family,hash_refresh(token),hash_refresh(csrf),now()+timedelta(days=settings.refresh_ttl_days),now()))
    return token, session_id, csrf


def audit(settings: Settings, actor_id: str | None, action: str, resource_type: str, outcome: str, resource_id: str | None = None, request_id: str | None = None) -> None:
    with db(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO audit_logs(id,actor_id,action,resource_type,resource_id,outcome,request_id,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)", (str(uuid4()),actor_id,action,resource_type,resource_id,outcome,request_id,now()))


def current_user(settings: Settings, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "): raise HTTPException(status_code=401, detail="认证凭据缺失")
    try: payload = jwt.decode(authorization[7:], settings.jwt_secret.get_secret_value(), algorithms=["HS256"], issuer=settings.jwt_issuer, audience=settings.jwt_audience)
    except jwt.PyJWTError: raise HTTPException(status_code=401, detail="无效或过期凭据")
    with db(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id,username,email,role,status,auth_version FROM users WHERE id=%s", (payload.get("sub"),)); user=cur.fetchone()
    if not user or user["status"] != "active" or user["auth_version"] != payload.get("ver"): raise HTTPException(status_code=401, detail="账号不可用")
    return user


def require_admin(user=Depends(current_user)):
    if user["role"] != "admin": raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def login_allowed(settings: Settings, identity: str) -> bool:
    try:
        client=redis.Redis.from_url(settings.redis_url, decode_responses=True); key="audiomind:v1:rate:login:"+hashlib.sha256(identity.lower().encode()).hexdigest(); count=client.incr(key); client.expire(key,300); return count <= settings.login_rate_limit
    except redis.RedisError: return False


def login_succeeded(settings: Settings, identity: str) -> None:
    """限流计数针对连续失败；合法登录后清除本账号计数，不清理其他 Redis 数据。"""
    with redis.Redis.from_url(settings.redis_url) as client:
        client.delete('audiomind:v1:rate:login:' + hashlib.sha256(identity.lower().encode()).hexdigest())
