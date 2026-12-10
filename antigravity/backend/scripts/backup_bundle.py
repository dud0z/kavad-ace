"""내부 백업 파일의 SHA-256·경로 검증과 빈 저장소 복구. 분석 도구는 실행하지 않는다."""
import argparse
import hashlib
import json
import re
import shutil
import tarfile
from pathlib import Path, PurePosixPath

FORMAT = "kavad-stack-backup/v1"
CHUNK = 1024 * 1024


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            value.update(chunk)
    return value.hexdigest()


def safe_name(value: str) -> str:
    path = PurePosixPath(value)
    reserved = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.I)
    if (not value or not path.parts or any(char in value for char in '\\:<>"|?*') or path.is_absolute()
            or path.as_posix() != value or any(part in (".", "..") for part in path.parts)
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or any(part.endswith((".", " ")) for part in path.parts)
            or any(reserved.match(part) for part in path.parts)):
        raise ValueError("백업에 허용되지 않는 파일 경로가 있습니다.")
    return value


def inventory(root: Path) -> list[dict]:
    if root.is_symlink() or not root.is_dir():
        raise ValueError("저장소는 일반 디렉터리여야 합니다.")
    files = []
    names = set()
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("저장소의 심볼릭 링크는 백업할 수 없습니다.")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError("저장소에 일반 파일이 아닌 항목이 있습니다.")
        name = safe_name(path.relative_to(root).as_posix())
        if name.casefold() in names:
            raise ValueError("대소문자만 다른 파일 경로가 있어 이식 가능한 복구를 보장할 수 없습니다.")
        names.add(name.casefold())
        files.append({"path": name, "size": path.stat().st_size, "sha256": digest(path)})
    return files


def check_references(metadata: dict, files: list[dict]):
    entries = {file["path"]: file for file in files}
    root = PurePosixPath(metadata["storage_root"])
    if root.as_posix() != "/app/storage":
        raise ValueError("백업 저장소의 기준 경로가 잘못됐습니다.")
    for reference in metadata.get("file_references", []):
        checksum = reference.get("sha256")
        if checksum is not None and (not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum)):
            raise ValueError("DB 파일 참조의 체크섬이 확정되지 않았거나 잘못됐습니다. 업로드를 완료하거나 폐기한 뒤 다시 백업하세요.")
        original = PurePosixPath(reference["path"])
        try:
            relative = safe_name(original.relative_to(root).as_posix())
        except ValueError:
            raise ValueError("DB의 파일 참조가 저장소 밖을 가리킵니다.") from None
        entry = entries.get(relative)
        if not entry:
            raise ValueError("DB가 참조하는 파일이 백업 저장소에 없습니다.")
        if checksum is not None and checksum != entry["sha256"]:
            raise ValueError("DB에 기록된 파일 체크섬과 실제 파일이 다릅니다.")


def pack(root: Path, directory: Path):
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8-sig"))
    if metadata.get("format") != FORMAT:
        raise ValueError("지원하지 않는 백업 형식입니다.")
    if (directory / "manifest.json").exists() or (directory / "storage.tar").exists():
        raise ValueError("이미 만들어진 백업을 덮어쓸 수 없습니다.")
    files = inventory(root)
    check_references(metadata, files)
    with tarfile.open(directory / "storage.tar", "w", format=tarfile.PAX_FORMAT) as archive:
        for entry in files:
            archive.add(root / entry["path"], arcname=entry["path"], recursive=False)
    manifest = {**metadata, "files": files, "database": {"name": "database.dump", "sha256": digest(directory / "database.dump")},
                "storage": {"name": "storage.tar", "sha256": digest(directory / "storage.tar")}}
    verify(directory, manifest)
    # 모든 파일 검증을 통과한 백업에만 완료 명세를 쓴다.
    with (directory / "manifest.json").open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")


def verify(directory: Path, manifest: dict | None = None) -> dict:
    if manifest is None:
        if (directory / "manifest.json").is_symlink():
            raise ValueError("백업 명세는 일반 파일이어야 합니다.")
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8-sig"))
    if manifest.get("format") != FORMAT or not isinstance(manifest.get("files"), list):
        raise ValueError("지원하지 않는 백업 형식입니다.")
    if (manifest.get("postgres_major") != 17 or manifest.get("adapter_mode") not in ("real", "mock")
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", manifest.get("backend_image_id", ""))
            or not isinstance(manifest.get("table_counts"), dict) or not manifest["table_counts"]
            or not isinstance(manifest.get("file_references"), list)
            or any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in manifest["table_counts"].values())):
        raise ValueError("백업의 DB·파일 메타데이터가 잘못됐습니다.")
    for key, expected_name in (("database", "database.dump"), ("storage", "storage.tar")):
        entry = manifest[key]
        if entry["name"] != expected_name or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]):
            raise ValueError("백업 파일 명세가 잘못됐습니다.")
        path = directory / expected_name
        if path.is_symlink() or not path.is_file() or digest(path) != entry["sha256"]:
            raise ValueError("백업 파일이 손상됐거나 체크섬이 다릅니다.")
    with (directory / "database.dump").open("rb") as stream:
        if stream.read(5) != b"PGDMP":
            raise ValueError("DB 백업이 PostgreSQL custom 형식이 아닙니다.")
    entries = {}
    names = set()
    for entry in manifest["files"]:
        name = safe_name(entry["path"])
        if name.casefold() in names or not isinstance(entry["size"], int) or entry["size"] < 0 or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]):
            raise ValueError("저장소 파일 명세가 잘못됐습니다.")
        names.add(name.casefold())
        entries[name] = entry
    seen = set()
    with tarfile.open(directory / "storage.tar", "r:") as archive:
        for member in archive:
            name = safe_name(member.name)
            expected = entries.get(name)
            if not member.isfile() or member.issparse() or name in seen or not expected or member.size != expected["size"]:
                raise ValueError("저장소 아카이브에 허용되지 않는 항목이 있습니다.")
            seen.add(name)
            value = hashlib.sha256()
            extracted = archive.extractfile(member)
            if extracted is None:
                raise ValueError("저장소 아카이브의 파일을 읽을 수 없습니다.")
            with extracted as stream:
                for chunk in iter(lambda: stream.read(CHUNK), b""):
                    value.update(chunk)
            if value.hexdigest() != expected["sha256"]:
                raise ValueError("저장소 파일의 체크섬이 다릅니다.")
    if seen != set(entries):
        raise ValueError("저장소 아카이브의 파일 목록이 명세와 다릅니다.")
    check_references(manifest, manifest["files"])
    return manifest


def unpack(directory: Path, target: Path):
    manifest = verify(directory)
    target.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or any(target.iterdir()):
        raise ValueError("파일 복구 대상은 빈 저장소여야 합니다.")
    # extractall 대신 검증된 일반 파일만 빈 대상 안에 직접 쓴다.
    with tarfile.open(directory / "storage.tar", "r:") as archive:
        for member in archive:
            destination = target / safe_name(member.name)
            destination.parent.mkdir(parents=True, exist_ok=True)
            extracted = archive.extractfile(member)
            if extracted is None:
                raise ValueError("저장소 아카이브의 파일을 읽을 수 없습니다.")
            with extracted as stream, destination.open("xb") as output:
                shutil.copyfileobj(stream, output, CHUNK)
    if inventory(target) != manifest["files"]:
        raise ValueError("복구된 파일 목록 또는 체크섬이 백업과 다릅니다.")


def main():
    parser = argparse.ArgumentParser(description="백업 파일의 무결성 검증과 빈 저장소 복구")
    parser.add_argument("action", choices=("pack", "verify", "unpack"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--storage", type=Path)
    args = parser.parse_args()
    if args.action == "pack":
        if args.storage is None:
            parser.error("pack에는 --storage가 필요합니다.")
        pack(args.storage, args.directory)
    elif args.action == "unpack":
        if args.storage is None:
            parser.error("unpack에는 --storage가 필요합니다.")
        unpack(args.directory, args.storage)
    else:
        verify(args.directory)
    result = verify(args.directory)
    print(json.dumps({"verified": True, "files": len(result["files"]), "bytes": sum(file["size"] for file in result["files"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
