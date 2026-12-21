"""服务器持有的逐文档外传授权；默认拒绝，每次请求重新读取以支持撤回。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
import pymysql
from .authorized_context import build_view, messages_for


class LLMError(RuntimeError):
    """只暴露稳定错误码，避免异常 URL、请求正文或凭证进入响应。"""


def endpoint_key(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("invalid endpoint")
    return urlunsplit((parsed.scheme, parsed.netloc.lower(), parsed.path.rstrip('/'), '', ''))


def load_document(settings: Any, context: dict) -> dict:
    """正文/父块边界只从 MySQL 读取，拒绝调用方伪造的原文快照。"""
    conn = pymysql.connect(host=settings.mysql_host,port=settings.mysql_port,user=settings.mysql_user,password=settings.mysql_password.get_secret_value(),database=settings.mysql_database,cursorclass=pymysql.cursors.DictCursor)
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT d.source_id,d.id AS document_id,v.id AS version_id,v.license,v.content,v.content_hash,p.char_start AS parent_start,p.char_end AS parent_end,p.content AS parent_content FROM documents d JOIN document_versions v ON v.document_id=d.id JOIN parent_chunks p ON p.document_id=d.id AND p.version_id=v.id WHERE d.id=%s AND v.id=%s AND p.id=%s AND d.deleted_at IS NULL', (context.get('document_id'),context.get('version_id'),context.get('parent_id')))
            row=cur.fetchone()
            if not row: raise ValueError('missing authoritative version')
            return row
    finally:
        conn.close()


def authorize(settings: Any, contexts: list[dict], purpose: str) -> list[dict]:
    """上下文内的 allowed 标志不具备授权效力，必须匹配服务器授权文件。"""
    try:
        payload = json.loads(Path(settings.llm_policy_path).read_text(encoding="utf-8"))
        if payload.get('schema_version') != 2:
            raise ValueError()
        grants = payload['grants']
        if not isinstance(grants, list):
            raise ValueError()
        endpoint = endpoint_key(settings.llm_base_url)
        provider = settings.llm_provider
        allowed = {v.strip() for v in settings.llm_allowed_sources.split(',') if v.strip()}
        if not contexts or not provider:
            raise ValueError()
        result = []
        for context in contexts:
            identity = ('source_id', 'document_id', 'version_id', 'license')
            if any(not isinstance(context.get(k), str) or not context[k].strip() for k in identity):
                raise ValueError()
            if context['source_id'] not in allowed:
                raise ValueError()
            matches = [g for g in grants if all(g.get(k) == context[k] for k in identity)]
            # 同一文档版本仅允许单一权威记录，避免撤回记录被另一个允许记录遮盖。
            if len(matches) != 1:
                raise ValueError()
            grant = matches[0]
            if not all(isinstance(grant.get(k),str) and grant[k].strip() for k in ('attribution','license_url')):
                raise ValueError()
            if (grant.get('external_llm_allowed') is not True
                    or grant.get('approved_provider') != provider
                    or grant.get('approved_model') != settings.llm_model
                    or endpoint_key(grant.get('approved_endpoint', '')) != endpoint
                    or purpose not in (grant.get('approved_purpose') if isinstance(grant.get('approved_purpose'), list) else [grant.get('approved_purpose')])):
                raise ValueError()
            region=grant.get('region_evidence', {})
            if (region.get('verified') is not True or region.get('processing_region') != 'china_mainland'
                    or region.get('model') != settings.llm_model or not region.get('workspace_id')
                    or not region.get('evidence_ref') or endpoint_key(region.get('endpoint','')) != endpoint):
                raise ValueError()
            result.extend(build_view(load_document(settings,context), context, grant))
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError, pymysql.MySQLError):
        raise LLMError('EXTERNAL_LLM_SOURCE_NOT_ALLOWED') from None


def verify_payload(settings: Any, body: bytes, contexts: list[dict], question: str, purpose: str) -> list[dict]:
    """核验即将发送的序列化字节；再次读 grant 与原文，防止撤回或正文变化。"""
    views=authorize(settings,contexts,purpose)
    try:
        payload=json.loads(body)
        if set(payload) != {'model','messages','temperature','max_tokens'} or payload['model'] != settings.llm_model or payload['messages'] != messages_for(question,views,purpose):
            raise ValueError()
    except (ValueError,KeyError,TypeError):
        raise LLMError('EXTERNAL_LLM_SOURCE_NOT_ALLOWED') from None
    return views
