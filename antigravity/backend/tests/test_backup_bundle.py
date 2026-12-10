"""백업 검증에는 일반 텍스트와 DB 형식의 식별자만 사용한다."""
import hashlib
import io
import json
import tarfile

import pytest

from scripts import backup_bundle as bundle


def make_backup(tmp_path):
    source = tmp_path / "source"
    directory = tmp_path / "backup"
    source.mkdir()
    directory.mkdir()
    (source / "uploads").mkdir()
    content = "일반 텍스트 검증 자료\n".encode()
    (source / "uploads" / "record.txt").write_bytes(content)
    sha = hashlib.sha256(content).hexdigest()
    metadata = {"format": bundle.FORMAT, "storage_root": "/app/storage", "postgres_major": 17,
                "adapter_mode": "mock", "backend_image_id": "sha256:" + "a" * 64,
                "table_counts": {"project": 2},
                "file_references": [{"path": "/app/storage/uploads/record.txt", "sha256": sha}]}
    (directory / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (directory / "database.dump").write_bytes(b"PGDMP-unit-test-marker")
    bundle.pack(source, directory)
    return source, directory


def test_round_trip_and_overwrite_refusal(tmp_path):
    source, directory = make_backup(tmp_path)
    target = tmp_path / "restored"
    bundle.unpack(directory, target)
    assert bundle.inventory(source) == bundle.inventory(target)
    with pytest.raises(ValueError, match="빈 저장소"):
        bundle.unpack(directory, target)
    assert (target / "uploads/record.txt").read_bytes() == (source / "uploads/record.txt").read_bytes()
    with pytest.raises(ValueError, match="덮어쓸"):
        bundle.pack(source, directory)


@pytest.mark.parametrize("name", ["", ".", "../outside", "/outside", "a/../b", "a//b", "a\\b", "C:drive", "CON.txt", "a/LPT1", "a.", "a ", "a?b", "a\x00b"])
def test_invalid_names(name):
    with pytest.raises(ValueError):
        bundle.safe_name(name)


@pytest.mark.parametrize("filename", ["database.dump", "storage.tar"])
def test_tampering_rejected_before_writing(tmp_path, filename):
    _, directory = make_backup(tmp_path)
    with (directory / filename).open("ab") as stream:
        stream.write(b"tampered")
    target = tmp_path / "target"
    with pytest.raises(ValueError, match="체크섬"):
        bundle.unpack(directory, target)
    assert not target.exists()


def test_missing_reference_does_not_publish_manifest(tmp_path):
    source, directory = make_backup(tmp_path)
    # 새 백업 경로에서 DB 참조와 파일이 일치하지 않는 실패를 검사한다.
    other = tmp_path / "other"
    other.mkdir()
    (other / "metadata.json").write_bytes((directory / "metadata.json").read_bytes())
    (other / "database.dump").write_bytes((directory / "database.dump").read_bytes())
    (source / "uploads/record.txt").unlink()
    with pytest.raises(ValueError, match="없습니다"):
        bundle.pack(source, other)
    assert not (other / "manifest.json").exists()


def test_wrong_reference_checksum(tmp_path):
    _, directory = make_backup(tmp_path)
    manifest = bundle.verify(directory)
    manifest["file_references"][0]["sha256"] = "b" * 64
    with pytest.raises(ValueError, match="DB에 기록"):
        bundle.verify(directory, manifest)


@pytest.mark.parametrize("checksum", ["", "A" * 64, 42])
def test_unfinished_or_invalid_checksum_is_rejected_before_restore(tmp_path, checksum):
    _, directory = make_backup(tmp_path)
    manifest = bundle.verify(directory)
    manifest["file_references"][0]["sha256"] = checksum
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    target = tmp_path / "target"
    with pytest.raises(ValueError, match="업로드를 완료하거나 폐기"):
        bundle.unpack(directory, target)
    assert not target.exists()


def test_reference_without_recorded_checksum_preserves_structure_backup(tmp_path):
    _, directory = make_backup(tmp_path)
    manifest = bundle.verify(directory)
    manifest["file_references"][0]["sha256"] = None
    assert bundle.verify(directory, manifest) == manifest


@pytest.mark.parametrize("kind", ["traversal", "symlink", "hardlink", "duplicate"])
def test_unsafe_archive_members(tmp_path, kind):
    _, directory = make_backup(tmp_path)
    manifest = bundle.verify(directory)
    content = b"marker"
    name = "../outside" if kind == "traversal" else "uploads/record.txt"
    with tarfile.open(directory / "storage.tar", "w") as archive:
        member = tarfile.TarInfo(name)
        member.size = len(content)
        if kind in ("symlink", "hardlink"):
            member.type = tarfile.SYMTYPE if kind == "symlink" else tarfile.LNKTYPE
            member.linkname = "/outside"
            member.size = 0
        archive.addfile(member, io.BytesIO(content) if member.isfile() else None)
        if kind == "duplicate":
            archive.addfile(member, io.BytesIO(content))
    manifest["files"] = [{"path": "uploads/record.txt", "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}]
    manifest["file_references"] = []
    manifest["storage"]["sha256"] = bundle.digest(directory / "storage.tar")
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    target = tmp_path / "target"
    with pytest.raises(ValueError):
        bundle.unpack(directory, target)
    assert not target.exists()
