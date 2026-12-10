"""작업별 임시 경로와 전역 설정의 복구를 로컬 단위 검사로 확인한다."""
import os
from pathlib import Path
import tempfile
from typing import cast

import pytest

from config import settings
from services.execution_context import configure_attempt_temp


_TEMP_VARIABLES = ("TMPDIR", "TEMP", "TMP")
_TOKEN = "0123456789abcdef" * 2


@pytest.fixture
def attempt_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    artifact_root = (tmp_path / "artifacts").resolve()
    monkeypatch.setattr(settings, "ARTIFACT_DIR", artifact_root)
    # 함수가 직접 바꾸는 전역값도 pytest 종료 처리에서 원래 상태로 복구한다.
    monkeypatch.setattr(tempfile, "tempdir", None)
    for name in _TEMP_VARIABLES:
        monkeypatch.setenv(name, str(tmp_path / "previous-temp"))
    return artifact_root


@pytest.mark.parametrize("job_id", ["job_1-A", "j" * 50])
def test_attempt_temp_owns_environment_and_default_tempfiles(attempt_root: Path, job_id: str) -> None:
    scratch = configure_attempt_temp(42, job_id, _TOKEN)

    assert scratch == attempt_root / "run_42" / job_id / f"attempt_{_TOKEN}" / "scratch"
    assert scratch.is_dir()
    assert scratch.resolve().is_relative_to(attempt_root)
    assert {name: os.environ[name] for name in _TEMP_VARIABLES} == {
        name: str(scratch) for name in _TEMP_VARIABLES
    }
    assert tempfile.tempdir == str(scratch)
    assert Path(tempfile.gettempdir()) == scratch
    with tempfile.NamedTemporaryFile() as temporary_file:
        assert Path(temporary_file.name).parent == scratch
    with tempfile.TemporaryDirectory() as temporary_directory:
        assert Path(temporary_directory).parent == scratch


def test_repeated_setup_keeps_files_and_separates_attempts(attempt_root: Path) -> None:
    first = configure_attempt_temp(42, "job_1-A", _TOKEN)
    marker = first / "existing.txt"
    marker.write_text("기존 임시 파일", encoding="utf-8")

    assert configure_attempt_temp(42, "job_1-A", _TOKEN) == first
    second = configure_attempt_temp(42, "job_1-A", "a" * 32)

    assert second != first
    assert second.parent.parent == first.parent.parent
    assert marker.read_text(encoding="utf-8") == "기존 임시 파일"
    assert Path(tempfile.gettempdir()) == second
    assert all(os.environ[name] == str(second) for name in _TEMP_VARIABLES)


@pytest.mark.parametrize("job_id", [
    "", ".", "..", "../outside", "..\\outside", "/outside", "C:\\outside",
    "job/name", "job name", "j" * 51, "작업", "job\n",
])
def test_invalid_job_id_is_rejected_without_side_effects(attempt_root: Path, job_id: str) -> None:
    previous_environment = {name: os.environ[name] for name in _TEMP_VARIABLES}

    with pytest.raises(ValueError, match="실행 식별자"):
        configure_attempt_temp(42, job_id, _TOKEN)

    assert not attempt_root.exists()
    assert tempfile.tempdir is None
    assert {name: os.environ[name] for name in _TEMP_VARIABLES} == previous_environment


@pytest.mark.parametrize("token", [
    "", "a" * 31, "a" * 33, "A" * 32, "g" * 32, "../" + "a" * 32, _TOKEN + "\n",
])
def test_invalid_token_is_rejected_without_side_effects(attempt_root: Path, token: str) -> None:
    previous_environment = {name: os.environ[name] for name in _TEMP_VARIABLES}

    with pytest.raises(ValueError, match="실행 식별자"):
        configure_attempt_temp(42, "job_1-A", token)

    assert not attempt_root.exists()
    assert tempfile.tempdir is None
    assert {name: os.environ[name] for name in _TEMP_VARIABLES} == previous_environment


def test_run_path_cannot_escape_artifact_root(attempt_root: Path) -> None:
    previous_environment = {name: os.environ[name] for name in _TEMP_VARIABLES}
    # DB 정수 계약을 벗어난 입력도 경로 밖에 쓰기 전에 거부해야 한다.
    invalid_run_id = cast(int, "1/../../outside")

    with pytest.raises(ValueError, match="저장소 범위"):
        configure_attempt_temp(invalid_run_id, "job_1-A", _TOKEN)

    assert not attempt_root.exists()
    assert not (attempt_root.parent / "outside").exists()
    assert tempfile.tempdir is None
    assert {name: os.environ[name] for name in _TEMP_VARIABLES} == previous_environment


@pytest.mark.parametrize("variables_present", [False, True])
def test_monkeypatch_restores_environment_and_tempfile_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variables_present: bool,
) -> None:
    previous_temp = tmp_path / "previous-temp"
    previous_temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(previous_temp))
    for name in _TEMP_VARIABLES:
        if variables_present:
            monkeypatch.setenv(name, str(previous_temp))
        else:
            monkeypatch.delenv(name, raising=False)
    previous_environment = {name: os.environ.get(name) for name in _TEMP_VARIABLES}
    previous_cache = tempfile.tempdir
    previous_artifact_root = settings.ARTIFACT_DIR

    with monkeypatch.context() as isolated:
        isolated.setattr(settings, "ARTIFACT_DIR", tmp_path / "artifacts")
        isolated.setattr(tempfile, "tempdir", None)
        for name in _TEMP_VARIABLES:
            # 없던 변수의 생성도 undo 대상에 포함되도록 먼저 등록한다.
            isolated.setenv(name, str(previous_temp))
        scratch = configure_attempt_temp(42, "job_1-A", _TOKEN)
        assert Path(tempfile.gettempdir()) == scratch
        assert all(os.environ[name] == str(scratch) for name in _TEMP_VARIABLES)

    assert settings.ARTIFACT_DIR == previous_artifact_root
    assert tempfile.tempdir == previous_cache
    assert Path(tempfile.gettempdir()) == previous_temp
    assert {name: os.environ.get(name) for name in _TEMP_VARIABLES} == previous_environment
