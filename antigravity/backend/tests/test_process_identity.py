"""고정 /proc 그래프로 세션 세대와 소유권이 모호할 때의 신호 금지를 검증한다."""
from __future__ import annotations

from services import process_identity as identity
from services import process_runtime as runtime

NAMESPACE = {"host_boot_id": "검증 부팅", "pid_namespace": "pid:[검증]"}


def member(pid: int, birth: int, sid: int, ppid: int = 1) -> dict:
    return {**NAMESPACE, "pid": pid, "start_ticks": birth, "sid": sid, "pgid": sid,
            "ppid": ppid, "state": "S", "rss_bytes": 4096}


def use_graph(monkeypatch, graph: dict[int, dict]) -> None:
    monkeypatch.setattr(identity, "namespace_identity", lambda: dict(NAMESPACE))
    monkeypatch.setattr(identity, "scan_processes", lambda: (dict(graph), True))
    monkeypatch.setattr(identity, "read_process", graph.get)


def use_clock(monkeypatch) -> None:
    elapsed = [0.0]

    def advance(seconds: float) -> None:
        elapsed[0] += seconds

    monkeypatch.setattr(runtime.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(runtime.time, "sleep", advance)


def sessions(known: list[dict], root: dict) -> dict[int, dict]:
    stored = next(item for item in known if item["pid"] == root["pid"] and item["start_ticks"] == root["start_ticks"])
    return {item["sid"]: item for item in stored["observed_sessions"]}


def test_dead_detached_leader_does_not_hide_unseen_orphan(monkeypatch):
    root, detached = member(100, 10, 100), member(200, 20, 200, 100)
    orphan = member(300, 30, 200)
    graph = {100: root, 300: orphan}
    use_graph(monkeypatch, graph)
    known, complete = identity.discover_tree(root, [root, detached])
    assert complete is False
    assert {item["pid"] for item in known} == {100, 200}
    record = sessions(known, root)[200]
    assert record["leader_start_ticks"] == 20 and record["tombstoned"] is True

    signals = []

    def terminate(expected, _signum):
        signals.append(expected["pid"])
        assert expected["pid"] == 100, "소유권을 증명하지 못한 손자에게 신호를 보냈습니다."
        graph.pop(100)
        return True

    monkeypatch.setattr(runtime, "signal_process", terminate)
    use_clock(monkeypatch)
    verified, preserved = runtime.stop_tree(root, known, {"stop_grace_seconds": 0, "poll_interval_seconds": 0.1})
    assert verified is False and signals == [100]
    assert 300 in graph and sessions(preserved, root)[200]["tombstoned"] is True


def test_absent_reused_session_leader_never_adopts_or_signals_foreign_member(monkeypatch):
    root = member(100, 10, 100)
    # 원래 100/10과 재사용된 100/900 리더가 모두 사라진 뒤의 무관한 구성원이다.
    graph = {101: member(101, 901, 100)}
    use_graph(monkeypatch, graph)
    known, complete = identity.discover_tree(root, [root])
    assert complete is False and [item["pid"] for item in known] == [100]
    assert sessions(known, root)[100]["tombstoned"] is True
    signals = []
    monkeypatch.setattr(runtime, "signal_process", lambda expected, _signum: signals.append(expected["pid"]))
    use_clock(monkeypatch)
    verified, _ = runtime.stop_tree(root, known, {"stop_grace_seconds": 0, "poll_interval_seconds": 0.1})
    assert verified is False and signals == [] and 101 in graph


def test_session_reuse_evidence_survives_reused_leader_exit(monkeypatch):
    root = member(100, 10, 100)
    graph = {100: member(100, 900, 100), 101: member(101, 901, 100)}
    use_graph(monkeypatch, graph)
    known, complete = identity.discover_tree(root, [root])
    assert complete is False and len(known) == 1
    assert sessions(known, root)[100]["reuse_detected"] is True
    graph.pop(100)
    known, complete = identity.discover_tree(root, known)
    assert complete is False and len(known) == 1
    record = sessions(known, root)[100]
    assert record["leader_start_ticks"] == 10 and record["reuse_detected"] is True
    assert record["tombstoned"] is True


def test_live_owned_member_preserves_detached_session_after_leader_exit(monkeypatch):
    root, detached = member(100, 10, 100), member(200, 20, 200, 100)
    graph = {100: root, 200: detached, 300: member(300, 30, 200)}
    use_graph(monkeypatch, graph)
    known, complete = identity.discover_tree(root, [root, detached])
    assert complete is True and {item["pid"] for item in known} == {100, 200, 300}
    graph.pop(200)
    graph[400] = member(400, 40, 200)
    known, complete = identity.discover_tree(root, known)
    assert complete is True and {item["pid"] for item in known} == {100, 200, 300, 400}
    record = sessions(known, root)[200]
    assert record["leader_start_ticks"] == 20 and record["tombstoned"] is False


def test_session_birth_excludes_older_foreign_member(monkeypatch):
    root, detached = member(100, 10, 100), member(200, 20, 200, 100)
    graph = {100: root, 200: detached, 300: member(300, 15, 200)}
    use_graph(monkeypatch, graph)
    known, complete = identity.discover_tree(root, [root, detached])
    assert complete is False and {item["pid"] for item in known} == {100, 200}
