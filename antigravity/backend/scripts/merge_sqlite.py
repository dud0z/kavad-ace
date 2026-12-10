"""구 SQLite·파일을 운영 PostgreSQL에 충돌 없이 병합한다. 검증 전 원본은 삭제하지 않는다."""
import argparse
import hashlib
import json
import shutil
import tempfile
import uuid
from typing import Any
from pathlib import Path
from sqlalchemy import MetaData, create_engine, select, text
from database import Base
from config import settings
from models import DataImport, utcnow
from scripts.migrate_schema import upgrade
from scripts.migrate_sqlite import rebase_storage
from storage import sha256_file

ORDER = ("pathogen_profile", "project", "analysis_run", "job", "upload_file", "sequence", "artifact", "structure", "approval", "epitope_prediction")
KEYS = {"profile_id": "pathogen_profile", "pathogen_profile_id": "pathogen_profile", "project_id": "project",
        "run_id": "analysis_run", "job_id": "job", "origin_job_id": "job", "retry_of": "job",
        "latest_alignment_job": "job", "latest_prediction_job": "job", "search_job_id": "job",
        "upload_id": "upload_file", "sequence_id": "sequence", "structure_id": "structure",
        "predicted_structure_id": "structure", "approval_id": "approval", "artifact_id": "artifact",
        "pdb_artifact_id": "artifact", "scores_artifact_id": "artifact"}


def remap(value, maps, source_storage, target_storage, key=""):
    if isinstance(value, dict):
        return {field: remap(item, maps, source_storage, target_storage, field) for field, item in value.items()}
    if isinstance(value, list):
        if key in ("artifact_ids", "selected_ids", "sequence_ids"):
            kind = "artifact" if key == "artifact_ids" else "sequence"
            return [maps[kind][str(item)] for item in value]
        return [remap(item, maps, source_storage, target_storage) for item in value]
    if key in KEYS and value is not None:
        mapping = maps[KEYS[key]]
        if str(value) not in mapping:
            raise ValueError(f"원본 JSON의 {key} 참조가 끊겼습니다.")
        return mapping[str(value)]
    if isinstance(value, str) and value.replace("\\", "/").startswith(source_storage.replace("\\", "/").rstrip("/") + "/"):
        return rebase_storage(value, source_storage, target_storage)
    return value


def merge(source_file: Path, source_files: Path, source_storage: str, target, target_files: Path):
    fingerprint = sha256_file(source_file)
    source = create_engine(f"sqlite:///file:{source_file.resolve().as_posix()}?mode=ro&uri=true")
    metadata = MetaData()
    metadata.reflect(source)
    if set(metadata.tables) - set(ORDER):
        raise ValueError("지원하지 않는 원본 테이블이 있습니다. 자동으로 무시하지 않습니다.")
    with source.connect() as conn:
        rows = {name: [dict(row) for row in conn.execute(select(metadata.tables[name])).mappings()]
                if name in metadata.tables else [] for name in ORDER}
    source.dispose()
    namespace = "legacy_" + fingerprint[:16]
    destination = target_files / namespace
    if destination.is_symlink() or source_files.is_symlink():
        raise ValueError("이관 저장소는 일반 디렉터리여야 합니다.")
    files = {}
    mismatches = []
    for name in ORDER:
        for row in rows[name]:
            for field in ("path", "artifact_path", "saved_path"):
                value = row.get(field)
                if not value:
                    continue
                local = Path(rebase_storage(value, source_storage, str(source_files.resolve())))
                if not local.is_file() or local.is_symlink():
                    raise ValueError(f"원본 {name}.{field} 파일이 없습니다.")
                checksum = sha256_file(local)
                if row.get("sha256") and checksum != row["sha256"]:
                    if name != "artifact":
                        raise ValueError(f"원본 {name}.{field} 체크섬 불일치")
                    mismatches.append({"source_artifact_id": row["id"], "expected_sha256": row["sha256"], "actual_sha256": checksum})
                    row["original_sha256"] = row["sha256"]
                    row["sha256"] = checksum
                    row["integrity_status"] = "LEGACY_MISMATCH"
                    row["restricted"] = True
                relative = local.relative_to(source_files.resolve())
                files[str(relative)] = checksum
    # DB 참조 밖의 캐시·입력 파일도 버리지 않는다.
    for local in source_files.rglob("*"):
        if local.is_symlink():
            raise ValueError("원본 저장소에 심볼릭 링크가 있습니다.")
        if local.is_file():
            files[str(local.relative_to(source_files))] = sha256_file(local)
    with target.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(2026101901)"))
        previous = conn.execute(select(DataImport.__table__).where(DataImport.source_sha256 == fingerprint)).mappings().first()
        if previous:
            verify_files(destination, previous["manifest_json"]["files"])
            return previous["manifest_json"]
        if destination.exists():
            raise ValueError("미확정 이관 폴더가 이미 있습니다. 확인 없이 덮어쓰지 않습니다.")
        maps: dict[str, dict[str, Any]] = {name: {} for name in ORDER}
        for name in ORDER:
            for row in rows[name]:
                old_id = row["id"]
                if name == "job":
                    new_id = f"L-{fingerprint[:8]}-{hashlib.sha256(str(old_id).encode()).hexdigest()[:24]}"
                elif name == "pathogen_profile":
                    existing = conn.execute(text("SELECT id FROM pathogen_profile WHERE code=:code"), {"code": row["code"]}).scalar()
                    new_id = existing or conn.scalar(text(f"SELECT nextval(pg_get_serial_sequence('{name}','id'))"))
                else:
                    new_id = conn.scalar(text(f"SELECT nextval(pg_get_serial_sequence('{name}','id'))"))
                maps[name][str(old_id)] = new_id
        batches = {}
        copied_counts = {}
        for name in ORDER:
            table = Base.metadata.tables[name]
            count = 0
            for original in rows[name]:
                values = {key: value for key, value in original.items() if key in table.c}
                values["id"] = maps[name][str(original["id"])]
                if name == "pathogen_profile" and conn.execute(select(table.c.id).where(table.c.id == values["id"])).first():
                    continue
                for key in list(values):
                    if key == "id" or key == "profile_snapshot_json":
                        continue
                    values[key] = remap(values[key], maps, source_storage, str(destination), key)
                if "restricted" in table.c:
                    values["restricted"] = values.get("restricted") is not False
                for column in table.c:
                    if not column.nullable and column.server_default is not None and values.get(column.name) is None:
                        values.pop(column.name, None)
                if name == "analysis_run":
                    values["parameters_json"] = {**(values.get("parameters_json") or {}), "legacy_import": {
                        "source_sha256": fingerprint, "source_run_id": original["id"],
                        "source_profile_id": (original.get("profile_snapshot_json") or {}).get("profile_id")}}
                logs = original.get("logs") if name == "job" else None
                if name == "job":
                    values["retry_of"] = None
                    if values.get("status") in ("QUEUED", "RUNNING", "CANCEL_REQUESTED"):
                        values.update(status="FAILED", error_class="STACK_MIGRATED", error_message="이관 중 작업 중단. 재시도하세요.", ended_at=utcnow())
                if name == "epitope_prediction":
                    pair = (values["run_id"], values["epitope_type"])
                    if pair not in batches:
                        batches[pair] = conn.scalar(Base.metadata.tables["result_batch"].insert().values(
                            run_id=pair[0], epitope_type=pair[1], provenance_json={"legacy_source": fingerprint, "linkage": "unverified"}).returning(Base.metadata.tables["result_batch"].c.id))
                    values["batch_id"] = batches[pair]
                conn.execute(table.insert().values(**values))
                if logs:
                    conn.execute(Base.metadata.tables["job_log"].insert().values(job_id=values["id"], message=logs))
                if name == "sequence":
                    conn.execute(Base.metadata.tables["sequence_occurrence"].insert().values(sequence_id=values["id"], evidence_json={
                        "source_database": fingerprint, "source_sequence_id": original["id"], "source": original["source"],
                        "metadata": original.get("metadata_json"), "restricted": values.get("restricted", True)}))
                count += 1
            copied_counts[name] = count
        # 자기 참조는 모든 Job을 넣은 후 복원한다.
        for original in rows["job"]:
            if original.get("retry_of"):
                conn.execute(text("UPDATE job SET retry_of=:parent WHERE id=:id"), {"parent": maps["job"][str(original["retry_of"])], "id": maps["job"][str(original["id"])]})
        for relative_name in files:
            destination_file = destination / relative_name
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_files / relative_name, destination_file)
        verify_files(destination, files)
        for name in ORDER:
            table = Base.metadata.tables[name]
            expected = len(rows[name])
            actual = len(conn.execute(select(table.c.id).where(table.c.id.in_(list(maps[name].values())))).all())
            if actual != expected:
                raise ValueError(f"{name} 이관 건수 불일치")
        manifest = {"source_sha256": fingerprint, "source_counts": {key: len(value) for key, value in rows.items()},
                    "inserted_counts": copied_counts, "id_maps": maps, "files": files,
                    "storage_root": str(destination), "snapshot_policy": "original JSON preserved", "integrity_mismatches": mismatches}
        conn.execute(Base.metadata.tables["data_import"].insert().values(source_sha256=fingerprint, manifest_json=manifest))
    return manifest


def verify_files(destination: Path, files: dict) -> None:
    for relative, checksum in files.items():
        path = destination / relative
        if not path.is_file() or sha256_file(path) != checksum:
            raise ValueError("이관 파일의 체크섬 불일치")


def verify_rows(source_file: Path, target, manifest):
    source = create_engine(f"sqlite:///file:{source_file.resolve().as_posix()}?mode=ro&uri=true")
    with source.connect() as src, target.connect() as dst:
        for name, mapping in manifest["id_maps"].items():
            table = Base.metadata.tables[name]
            if len(dst.execute(select(table.c.id).where(table.c.id.in_(list(mapping.values())))).all()) != manifest["source_counts"][name]:
                raise ValueError("이관 후 DB 건수 불일치")
        for old_id, new_id in manifest["id_maps"]["analysis_run"].items():
            old = src.scalar(text("SELECT profile_snapshot_json FROM analysis_run WHERE id=:id"), {"id": int(old_id)})
            new = dst.scalar(text("SELECT profile_snapshot_json FROM analysis_run WHERE id=:id"), {"id": new_id})
            if json.loads(old) != new:
                raise ValueError("원본 스냅샷 불일치")
        for old_id, new_id in manifest["id_maps"]["job"].items():
            old = src.scalar(text("SELECT logs FROM job WHERE id=:id"), {"id": old_id}) or ""
            new = dst.scalar(text("SELECT COALESCE(string_agg(message,'' ORDER BY id),'') FROM job_log WHERE job_id=:id"), {"id": new_id})
            if old != new:
                raise ValueError("원본 로그 불일치")
        for new_id in manifest["id_maps"]["artifact"].values():
            row = dst.execute(select(Base.metadata.tables["artifact"]).where(Base.metadata.tables["artifact"].c.id == new_id)).mappings().one()
            if sha256_file(Path(row["path"])) != row["sha256"]:
                raise ValueError("이관 후 산출물 DB·파일 체크섬 불일치")
        for old_id, new_id in manifest["id_maps"]["sequence"].items():
            old = src.execute(text("SELECT sequence,sequence_hash,source FROM sequence WHERE id=:id"), {"id": int(old_id)}).one()
            new = dst.execute(text("SELECT sequence,sequence_hash,source FROM sequence WHERE id=:id"), {"id": new_id}).one()
            if tuple(old) != tuple(new):
                raise ValueError("서열 원문·해시·출처 불일치")
    source.dispose()
    verify_files(Path(manifest["storage_root"]), manifest["files"])


def refresh_artifacts(source_file: Path, target, manifest, source_storage: str):
    """이관된 JSON의 DB 식별자만 갱신한다. 계산 값과 원본 파일은 변경하지 않는다."""
    if manifest.get("artifact_refresh") == "ids-v1":
        return manifest
    root = Path(manifest["storage_root"])
    maps = manifest["id_maps"]
    source = create_engine(f"sqlite:///file:{source_file.resolve().as_posix()}?mode=ro&uri=true")
    source_metadata = MetaData()
    source_metadata.reflect(source)
    with source.connect() as src, target.begin() as dst:
        dst.execute(text("SELECT pg_advisory_xact_lock(2026101901)"))
        for old in src.execute(select(source_metadata.tables["job"])).mappings():
            for field in ("params_json", "result_json"):
                value = remap(old.get(field), maps, source_storage, str(root), field)
                dst.execute(Base.metadata.tables["job"].update().where(Base.metadata.tables["job"].c.id == maps["job"][str(old["id"])]).values(**{field: value}))
        artifact = Base.metadata.tables["artifact"]
        rows = dst.execute(select(artifact).where(artifact.c.id.in_(list(maps["artifact"].values())), artifact.c.type == "ALIGNMENT_JSON")).mappings().all()
        refreshed = {}
        for row in rows:
            path = Path(row["path"])
            if str(path) in refreshed:
                continue
            relative = str(path.relative_to(root))
            original = root / "originals" / relative
            if original.exists():
                raise ValueError("미확정 JSON 갱신 원본이 있습니다. 자동으로 덮어쓰지 않습니다.")
            original.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, original)
            payload = remap(json.loads(path.read_text(encoding="utf-8")), maps, source_storage, str(root))
            for group in ("alignments", "excluded"):
                for item in payload.get(group, []):
                    old_id = str(item.get("id"))
                    if old_id in maps["sequence"]:
                        item["id"] = str(maps["sequence"][old_id])
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            checksum = sha256_file(path)
            refreshed[str(path)] = checksum
            manifest["files"][str(original.relative_to(root))] = sha256_file(original)
            manifest["files"][relative] = checksum
            dst.execute(artifact.update().where(artifact.c.path == str(path)).values(
                sha256=checksum, size_bytes=path.stat().st_size))
        manifest["artifact_refresh"] = "ids-v1"
        manifest["source_storage"] = source_storage
        manifest["refreshed_json_files"] = len(refreshed)
        dst.execute(Base.metadata.tables["data_import"].update().where(DataImport.source_sha256 == manifest["source_sha256"]).values(manifest_json=manifest))
    source.dispose()
    return manifest


def main():
    parser = argparse.ArgumentParser(description="SQLite → PostgreSQL 병합 및 파일 검증")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--source-files", type=Path, required=True)
    parser.add_argument("--source-storage", required=True)
    parser.add_argument("--verify-only", action="store_true", help="임시 PostgreSQL에 이관 후 검증하고 임시 DB·파일 삭제")
    parser.add_argument("--check-existing", action="store_true", help="기존 이관 증빙과 행·파일을 읽기 전용으로 대조")
    args = parser.parse_args()
    target = create_engine(settings.DATABASE_URL, hide_parameters=True)
    admin = None
    test_name = None
    try:
        if args.check_existing:
            target = target.execution_options(postgresql_readonly=True)
            with target.connect() as conn:
                assert conn.scalar(text("SHOW transaction_read_only")) == "on"
                manifest = conn.scalar(select(DataImport.manifest_json).where(DataImport.source_sha256 == sha256_file(args.source)))
            if manifest is None:
                raise ValueError("이미 완료된 이관 증빙이 없습니다.")
            verify_rows(args.source, target, manifest)
            for original in args.source_files.rglob("*"):
                if not original.is_file():
                    continue
                relative = str(original.relative_to(args.source_files))
                expected = manifest["files"].get("originals/" + relative, manifest["files"].get(relative))
                if sha256_file(original) != expected:
                    raise ValueError("구 저장소의 파일이 이관 후 변경되었거나 누락됐습니다.")
            print(json.dumps({"read_only_verified": True, "source_counts": manifest["source_counts"], "files": len(manifest["files"])}, ensure_ascii=False))
            return
        if args.verify_only:
            admin = create_engine(settings.DATABASE_URL, isolation_level="AUTOCOMMIT", hide_parameters=True)
            test_name = "kavad_import_test_" + uuid.uuid4().hex[:12]
            with admin.connect() as conn:
                conn.exec_driver_sql(f'CREATE DATABASE "{test_name}"')
            target.dispose()
            target = create_engine(admin.url.set(database=test_name), hide_parameters=True)
        upgrade(target)
        if args.verify_only:
            with tempfile.TemporaryDirectory(prefix="kavad-import-") as directory:
                manifest = merge(args.source, args.source_files, args.source_storage, target, Path(directory))
                manifest = refresh_artifacts(args.source, target, manifest, args.source_storage)
                verify_rows(args.source, target, manifest)
                assert merge(args.source, args.source_files, args.source_storage, target, Path(directory)) == manifest
        else:
            manifest = merge(args.source, args.source_files, args.source_storage, target, settings.STORAGE_DIR)
            manifest = refresh_artifacts(args.source, target, manifest, args.source_storage)
            verify_rows(args.source, target, manifest)
        print(json.dumps({"source_sha256": manifest["source_sha256"], "source_counts": manifest["source_counts"],
                          "verified_files": len(manifest["files"]), "quarantined_artifacts": len(manifest["integrity_mismatches"])}, ensure_ascii=False))
    finally:
        target.dispose()
        if admin and test_name:
            with admin.connect() as conn:
                conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{test_name}" WITH (FORCE)')
            admin.dispose()


if __name__ == "__main__":
    main()
