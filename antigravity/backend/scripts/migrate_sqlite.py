"""SQLite 이관의 경로 변환. 실행은 검증 가능한 병합 경로를 공통 사용한다."""
from pathlib import PurePosixPath, PureWindowsPath


def rebase_storage(value: str, source_storage: str, target_storage: str) -> str:
    """Windows에서 저장한 절대 경로도 Linux 컨테이너 경로로 이관할 수 있다."""
    source_path = PureWindowsPath if "\\" in source_storage or ":" in source_storage else PurePosixPath
    target_path = PureWindowsPath if "\\" in target_storage or ":" in target_storage else PurePosixPath
    original, root = source_path(value), source_path(source_storage)
    destination = target_path(target_storage)
    if not original.is_absolute() or not root.is_absolute() or not destination.is_absolute() or ".." in original.parts or ".." in destination.parts:
        raise ValueError("산출물 경로와 원본 저장소는 상위 경로 이동이 없는 절대 경로여야 합니다.")
    return str(destination / original.relative_to(root))


if __name__ == "__main__":
    from scripts.merge_sqlite import main
    main()
