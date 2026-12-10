"""작은 공개 fixture를 현대 청크 API로 전송하는 회귀 검사 공통 도우미다."""


def upload_and_validate(client, wait, run_id: int, filename: str, content: bytes | str) -> dict:
    body = content.encode() if isinstance(content, str) else content
    created = client.post(f"/api/runs/{run_id}/upload-sessions", json={"original_name": filename, "size_bytes": len(body)})
    assert created.status_code == 200, created.text
    session = created.json()
    base = f"/api/runs/{run_id}/upload-sessions/{session['upload_id']}"
    for offset in range(0, len(body), session["chunk_bytes"]):
        received = client.put(f"{base}/chunk?offset={offset}", content=body[offset:offset + session["chunk_bytes"]])
        assert received.status_code == 200, received.text
    accepted = client.post(base + "/finish")
    assert accepted.status_code == 200, accepted.text
    result = wait(client, accepted.json()["job"]["job_id"])
    assert result["status"] == "SUCCEEDED", result
    restored = client.get(base)
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "VALIDATED"
    return restored.json()["report"]


def commit_validated(client, wait, run_id: int, upload_id: int) -> dict:
    accepted = client.post(f"/api/runs/{run_id}/upload-sessions/{upload_id}/commit")
    assert accepted.status_code == 200, accepted.text
    result = wait(client, accepted.json()["job"]["job_id"])
    assert result["status"] == "SUCCEEDED", result
    return result["result_json"]
