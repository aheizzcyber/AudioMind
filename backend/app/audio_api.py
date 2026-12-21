"""Audio Lab 的鉴权 API。上传按请求流限额，认证后才写入项目私有文件。"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import re
from typing import BinaryIO, Literal
from uuid import UUID, uuid4

import anyio
import pymysql
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict
from starlette.requests import ClientDisconnect

from . import audio_store
from .audio_dsp import AudioError, Params
from .settings import Settings

LOG = logging.getLogger(__name__)
PRIVATE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


class AnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audio_id: UUID
    request_id: UUID
    params: Params = Params()


class AudioRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except AudioError as exc:
                error = exc
            except RequestValidationError:
                error = AudioError(422, "INVALID_INPUT", "请检查音频参数或资源 ID")
            except (OSError, pymysql.MySQLError) as exc:
                LOG.warning("Audio Lab 依赖不可用 (%s)", type(exc).__name__)
                error = AudioError(503, "AUDIO_UNAVAILABLE", "音频存储或数据库暂不可用")
            return JSONResponse(
                {"error": {"code": error.code, "message": str(error), "details": []}, "request_id": str(uuid4())},
                status_code=error.status, headers=PRIVATE,
            )

        return handle


def payload(data: dict) -> JSONResponse:
    from fastapi.encoders import jsonable_encoder

    return JSONResponse({"data": jsonable_encoder(data), "request_id": str(uuid4())}, headers=PRIVATE)


def response(data: dict, status: int) -> JSONResponse:
    reply = payload(data)
    reply.status_code = status
    return reply


def display_name(raw: bytes) -> str:
    name = raw.decode("utf-8", "replace").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if char.isprintable()).strip()
    return name[:240] or "audio"


async def read_upload(request: Request, out: BinaryIO, limit: int) -> tuple[str, str]:
    try:
        from python_multipart import MultipartParser
        from python_multipart.exceptions import MultipartParseError
        from python_multipart.multipart import parse_options_header
    except ImportError as exc:
        raise AudioError(503, "UPLOAD_UNAVAILABLE", "上传解析依赖未配置") from exc

    media, options = parse_options_header(request.headers.get("content-type"))
    boundary = options.get(b"boundary", b"")
    if media != b"multipart/form-data" or not re.fullmatch(rb"[!-~]{1,70}", boundary):
        raise AudioError(415, "UNSUPPORTED_MEDIA", "上传必须是单个 multipart 音频文件")
    request_limit = limit + 16384
    declared = request.headers.get("content-length", "")
    if declared and (not declared.isdecimal() or len(declared) > 10 or int(declared) > request_limit):
        raise AudioError(413, "FILE_TOO_LARGE", "上传超过大小上限")
    invalid = AudioError(422, "INVALID_UPLOAD", "请求必须包含一个完整的 file 文件字段")
    digest = hashlib.sha256()
    fields: dict[bytes, bytes] = {}
    field, value = bytearray(), bytearray()
    received = size = header_size = parts = 0
    ended = False
    name = ""

    def begin():
        nonlocal parts
        parts += 1
        if parts != 1:
            raise invalid

    def append_header(target: bytearray, data: bytes, start: int, end: int):
        nonlocal header_size
        header_size += end - start
        if header_size > 8192:
            raise invalid
        target.extend(data[start:end])

    def save_header():
        key = bytes(field).lower()
        if key in fields or key == b"content-transfer-encoding":
            raise invalid
        fields[key] = bytes(value)
        field.clear()
        value.clear()

    def check_headers():
        nonlocal name
        kind, attributes = parse_options_header(fields.get(b"content-disposition"))
        if kind != b"form-data" or attributes.get(b"name") != b"file" or not attributes.get(b"filename"):
            raise invalid
        name = display_name(attributes[b"filename"])

    def write(data: bytes, start: int, end: int):
        nonlocal size
        size += end - start
        if size > limit:
            raise AudioError(413, "FILE_TOO_LARGE", "音频文件超过大小上限")
        chunk = memoryview(data)[start:end]
        out.write(chunk)
        digest.update(chunk)

    def complete():
        nonlocal ended
        ended = True

    parser = MultipartParser(boundary, {
        "on_part_begin": begin, "on_header_field": lambda *args: append_header(field, *args),
        "on_header_value": lambda *args: append_header(value, *args),
        "on_header_end": save_header, "on_headers_finished": check_headers,
        "on_part_data": write, "on_end": complete,
    })
    try:
        with anyio.fail_after(45):
            async for chunk in request.stream():
                received += len(chunk)
                if received > request_limit:
                    raise AudioError(413, "FILE_TOO_LARGE", "上传超过大小上限")
                if chunk:
                    await anyio.to_thread.run_sync(parser.write, chunk)
            parser.finalize()
    except TimeoutError as exc:
        raise AudioError(408, "UPLOAD_TIMEOUT", "音频上传超时") from exc
    except (MultipartParseError, ClientDisconnect) as exc:
        raise invalid from exc
    if not ended or not name or not size:
        raise invalid
    return name, digest.hexdigest()


def create_router(settings: Settings, get_current) -> APIRouter:
    router = APIRouter(prefix="/api/v1", route_class=AudioRoute)
    upload_slots = anyio.CapacityLimiter(2)

    @router.post("/audio/upload", status_code=201, openapi_extra={"requestBody": {"required": True, "content": {
        "multipart/form-data": {"schema": {"type": "object", "required": ["file"], "properties": {
            "file": {"type": "string", "format": "binary"},
        }}},
    }}})
    async def upload(request: Request, user=Depends(get_current)):
        owner = user["id"]
        try:
            upload_slots.acquire_nowait()
        except anyio.WouldBlock as exc:
            raise AudioError(429, "UPLOAD_BUSY", "当前上传繁忙，请稍后重试") from exc
        key = None
        try:
            key = await anyio.to_thread.run_sync(audio_store.begin_upload, settings, owner)
            tmp = audio_store.storage_path(settings, owner, key, temporary=True)
            tmp.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("xb") as out:
                name, sha = await read_upload(request, out, settings.max_upload_bytes)
            data = await anyio.to_thread.run_sync(audio_store.finalize_upload, settings, owner, key, name, sha)
        except BaseException:
            if key:
                with anyio.CancelScope(shield=True):
                    try:
                        await anyio.to_thread.run_sync(audio_store.abandon_upload, settings, owner, key)
                    except (OSError, AudioError, pymysql.MySQLError):
                        LOG.warning("上传等待后台清理 %s", key)
            raise
        finally:
            upload_slots.release()
        return response(data, 201)

    @router.get("/audio/files")
    def files(page: int = Query(1, ge=1, le=10000), page_size: int = Query(20, ge=1, le=100),
              user=Depends(get_current)):
        items, total = audio_store.list_files(settings, user["id"], page, page_size)
        return payload({"items": items, "total": total, "page": page, "page_size": page_size})

    @router.get("/audio/files/{key}/content")
    def content(key: UUID, user=Depends(get_current)):
        data = audio_store.get_file(settings, user["id"], str(key))
        path = audio_store.storage_path(settings, user["id"], str(key))
        try:
            info = path.stat()
        except FileNotFoundError as exc:
            raise audio_store.missing() from exc
        media = "audio/wav" if data["metadata"]["format"] == "wav" else "audio/mpeg"
        return FileResponse(path, media_type=media, headers=PRIVATE, stat_result=info)

    @router.delete("/audio/files/{key}", status_code=202)
    def remove_file(key: UUID, user=Depends(get_current)):
        audio_store.revoke(settings, user["id"], str(key), file=True)
        return response({"status": "deleting"}, 202)

    @router.post("/audio/analyze", status_code=202)
    def analyze(body: AnalyzeRequest, user=Depends(get_current)):
        return response(audio_store.queue(settings, user["id"], str(body.audio_id), str(body.request_id), body.params), 202)

    @router.get("/audio/analyses")
    def analyses(page: int = Query(1, ge=1, le=10000), page_size: int = Query(20, ge=1, le=100),
                 user=Depends(get_current)):
        items, total = audio_store.list_analyses(settings, user["id"], page, page_size)
        return payload({"items": items, "total": total, "page": page, "page_size": page_size})

    @router.get("/audio/analysis/{key}")
    def analysis(key: UUID, user=Depends(get_current)):
        return payload(audio_store.get_analysis(settings, user["id"], str(key)))

    @router.get("/audio/analysis/{key}/artifacts/{kind}")
    def artifact(key: UUID, kind: Literal["wave", "stft", "mel"], user=Depends(get_current)):
        return payload(audio_store.get_analysis(settings, user["id"], str(key), artifact=kind))

    @router.delete("/audio/analysis/{key}", status_code=202)
    def remove_analysis(key: UUID, user=Depends(get_current)):
        audio_store.revoke(settings, user["id"], str(key))
        return response({"status": "deleted"}, 202)

    @router.get("/jobs/{key}")
    def job(key: UUID, user=Depends(get_current)):
        data = audio_store.get_analysis(settings, user["id"], str(key), by_job=True)
        stage = {"queued": "queued", "running": "analyze", "success": "complete", "failed": "failed"}
        return payload({
            "job_id": data["job_id"], "type": "audio_analysis", "status": data["status"],
            "stage": stage[data["status"]], "progress_done": None, "progress_total": None, "attempt": 1,
            "created_at": data["created_at"], "updated_at": data["updated_at"],
            "finished_at": data["updated_at"] if data["status"] in ("success", "failed") else None,
            "error_code": data["error_code"], "error_summary": "音频分析未完成" if data["error_code"] else None,
            "result_ref": data["analysis_id"],
        })

    return router
