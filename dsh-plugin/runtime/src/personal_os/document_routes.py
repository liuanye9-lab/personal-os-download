from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from starlette.formparsers import MultiPartException

from .ingestors.documents import MAX_UPLOAD, MEDIA_TYPES
from .services import PersonalOS
from .services.documents import DocumentIngestionManager


class _LimitedDocumentUpload(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        if self.path != "/api/ingest/document":
            return handler

        async def limited(request: Request):
            limit = MAX_UPLOAD + 64 * 1024  # The file limit is rechecked before storage.
            reason = "文档上传超过 32 MiB，请分卷上传"
            declared_length = request.headers.get("content-length", "")
            if declared_length:
                try:
                    if int(declared_length) > limit:
                        raise HTTPException(413, reason)
                except ValueError as error:
                    raise HTTPException(400, "文档上传大小字段无效") from error
            consumed_bytes = 0

            async def receive():
                nonlocal consumed_bytes
                message = await request.receive()
                consumed_bytes += len(message.get("body", b""))
                if consumed_bytes > limit:
                    # MultiPartParser closes any files already spooled on this error.
                    raise MultiPartException(reason)
                return message

            try:
                return await handler(Request(request.scope, receive))
            except HTTPException as error:
                if error.status_code == 400 and error.detail == reason:
                    raise HTTPException(413, reason) from error
                raise

        return limited


def create_document_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/ingest/document", tags=["document-ingestion"], route_class=_LimitedDocumentUpload)

    @router.post("", status_code=202)
    def upload(file: UploadFile = File(...), skill_id: str | None = Form(default=None),
               prefix_instruction: str = Form(default="")):
        return DocumentIngestionManager(service_factory()).upload(
            file.file, file.filename or "", skill_id, prefix_instruction,
        )

    @router.post("/{source_id}/retry", status_code=202)
    def retry(source_id: str, payload: dict = Body(default={})):
        return DocumentIngestionManager(service_factory()).retry(
            source_id, payload.get("skill_id"), str(payload.get("prefix_instruction", "")),
        )

    @router.get("/{source_id}/original")
    def original(source_id: str):
        original_file = DocumentIngestionManager(service_factory()).original(source_id)
        if original_file is None:
            raise HTTPException(404, "本地原件不存在")
        path, filename, format = original_file
        return FileResponse(
            path, media_type=MEDIA_TYPES[format], filename=filename,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    return router
