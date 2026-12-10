"""요청 ID, 입력 내용을 제외한 구조화 로그, 공통 서버 오류 응답."""
import json
import logging
import time
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.concurrency import run_in_threadpool

from services.access_security import record_access

request_logger = logging.getLogger("kavad.requests")


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
        }
        if record.name == "kavad.requests":
            payload.update(json.loads(record.getMessage()))
        else:
            payload["message"] = record.getMessage()
            if record.exc_info and record.exc_info[0] is not None:
                payload["error_class"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=False)


class RequestTraceMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.monotonic()
        status = None
        error_class = None

        async def traced_send(message: Message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = [(key, value) for key, value in message.get("headers", []) if key.lower() != b"x-request-id"]
                message = {**message, "headers": [*headers, (b"x-request-id", request_id.encode("ascii"))]}
            await send(message)

        try:
            await self.app(scope, receive, traced_send)
        except Exception as exc:
            status = 500 if status is None else status
            error_class = type(exc).__name__
            raise
        finally:
            duration = round((time.monotonic() - started) * 1000, 2)
            if scope.get("path", "").startswith(("/api", "/docs", "/redoc", "/openapi.json")) and scope["path"] != "/api/health" and scope.get("method") != "OPTIONS":
                await run_in_threadpool(record_access, scope, status or 500, duration)
            # 본문·검색어·파일명·예외 원문을 기록하지 않는다. 라우트 템플릿만 남긴다.
            route = getattr(scope.get("route"), "path", "unmatched")
            request_logger.info(json.dumps({
                "event": "http_request", "request_id": request_id,
                "method": scope.get("method"), "route": route,
                "status": status, "duration_ms": duration,
                "error_class": error_class,
            }, ensure_ascii=False))


def install_observability(app: FastAPI):
    app.add_middleware(RequestTraceMiddleware)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, _exc: Exception):
        request_id = getattr(request.state, "request_id", uuid4().hex)
        return JSONResponse(status_code=500, content={
            "detail": "서버 요청을 처리하지 못했습니다. 잠시 후 다시 시도해주세요.",
            "request_id": request_id,
        }, headers={"X-Request-ID": request_id})
