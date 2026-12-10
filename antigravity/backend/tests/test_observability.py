"""DB를 사용하지 않는 공통 HTTP 동작의 회귀 테스트."""
import json
import logging
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from observability import JsonLogFormatter, install_observability


def test_request_id_and_private_input_omission(caplog):
    app = FastAPI()
    install_observability(app)

    @app.get("/probe/{item}")
    def probe(item: str):
        return {"ok": bool(item)}

    with caplog.at_level(logging.INFO, logger="kavad.requests"), TestClient(app) as client:
        first = client.get("/probe/example?note=PRIVATE_QUERY", headers={"X-Request-ID": "untrusted"})
        second = client.get("/probe/another")
    UUID(first.headers["X-Request-ID"])
    assert first.headers["X-Request-ID"] != second.headers["X-Request-ID"]
    events = [json.loads(record.getMessage()) for record in caplog.records if record.name == "kavad.requests"]
    assert events[0]["request_id"] == first.headers["X-Request-ID"]
    assert events[0]["route"] == "/probe/{item}"
    assert events[0]["status"] == 200
    assert "PRIVATE_QUERY" not in json.dumps(events)
    assert "example" not in json.dumps(events)


def test_unexpected_error_is_generic_and_correlated(caplog):
    app = FastAPI()
    install_observability(app)

    @app.get("/failure")
    def failure():
        raise RuntimeError("PRIVATE_INTERNAL_DETAIL")

    with caplog.at_level(logging.INFO, logger="kavad.requests"), TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/failure")
    assert response.status_code == 500
    assert response.json()["request_id"] == response.headers["X-Request-ID"]
    assert "PRIVATE_INTERNAL_DETAIL" not in response.text
    events = [json.loads(record.getMessage()) for record in caplog.records if record.name == "kavad.requests"]
    assert events[0]["error_class"] == "RuntimeError"
    assert events[0]["status"] == 500
    assert "PRIVATE_INTERNAL_DETAIL" not in json.dumps(events)


def test_existing_http_error_status_and_detail_are_preserved():
    app = FastAPI()
    install_observability(app)

    @app.get("/restricted")
    def restricted():
        raise HTTPException(403, "이 파일은 반출할 수 없습니다.")

    with TestClient(app) as client:
        response = client.get("/restricted")
        missing = client.get("/missing")
    assert response.status_code == 403
    assert response.json()["detail"] == "이 파일은 반출할 수 없습니다."
    UUID(response.headers["X-Request-ID"])
    assert missing.status_code == 404
    UUID(missing.headers["X-Request-ID"])


def test_structured_formatter_preserves_request_fields():
    record = logging.LogRecord("kavad.requests", logging.INFO, "", 0, json.dumps({"event": "http_request", "request_id": "test-id"}), (), None)
    formatted = json.loads(JsonLogFormatter().format(record))
    assert formatted["request_id"] == "test-id"
    assert formatted["event"] == "http_request"
    assert formatted["level"] == "INFO"
