#!/usr/bin/env bash
# Ubuntu의 독립 Compose 프로젝트에서만 실행하고 종료 시 해당 임시 자원을 정리한다.
set +x
set -eu

if [ "$(uname -s)" != Linux ] || [ ! -r /etc/os-release ]; then
    printf '%s\n' '이 검증 실행기는 Ubuntu Linux 전용입니다.' >&2
    exit 1
fi
if ! ( . /etc/os-release; [ "${ID:-}" = ubuntu ] ); then
    printf '%s\n' '이 검증 실행기는 Ubuntu Linux 전용입니다.' >&2
    exit 1
fi

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
command -v docker >/dev/null 2>&1 || { printf '%s\n' 'Docker CLI가 필요합니다.' >&2; exit 1; }
docker compose version >/dev/null

# 실제 .env 파일과 상속된 Compose 파일·프로필을 사용하지 않는다.
unset COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_ENV_FILES COMPOSE_PROFILES COMPOSE_PATH_SEPARATOR
COMPOSE_DISABLE_ENV_FILE=1
export COMPOSE_DISABLE_ENV_FILE

project_suffix=$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')
KAVAD_VERIFY_PASSWORD=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
case "$project_suffix:$KAVAD_VERIFY_PASSWORD" in
    *[!0-9a-f:]*|:*) printf '%s\n' '임시 검증 값 생성에 실패했습니다.' >&2; exit 1 ;;
esac
if [ "${#project_suffix}" -ne 24 ] || [ "${#KAVAD_VERIFY_PASSWORD}" -ne 64 ]; then
    printf '%s\n' '임시 검증 값 길이가 올바르지 않습니다.' >&2
    exit 1
fi
project_name="kavad_verify_$project_suffix"
KAVAD_VERIFY_IMAGE="kavad-resource-tests:$project_name"
export KAVAD_VERIFY_PASSWORD KAVAD_VERIFY_IMAGE

compose() {
    docker compose --env-file /dev/null --project-directory "$script_dir" \
        --project-name "$project_name" --file "$script_dir/compose.yaml" "$@"
}

# 이름 충돌 시 기존 컨테이너·볼륨·네트워크·이미지를 재사용하거나 정리하지 않는다.
existing_containers=$(docker ps -aq --filter "label=com.docker.compose.project=$project_name")
existing_volumes=$(docker volume ls -q --filter "label=com.docker.compose.project=$project_name")
existing_networks=$(docker network ls -q --filter "label=com.docker.compose.project=$project_name")
existing_images=$(docker image ls -q --filter "label=com.docker.compose.project=$project_name")
if [ -n "$existing_containers$existing_volumes$existing_networks$existing_images" ]; then
    printf '%s\n' '같은 이름의 Compose 프로젝트가 이미 존재하여 실행을 거부합니다.' >&2
    exit 1
fi
if docker image inspect "$KAVAD_VERIFY_IMAGE" >/dev/null 2>&1; then
    printf '%s\n' '같은 이름의 검증 이미지가 이미 존재하여 실행을 거부합니다.' >&2
    exit 1
fi

cleanup() {
    result=$?
    trap - EXIT HUP INT TERM
    if ! compose down --volumes --remove-orphans --timeout 10 >/dev/null; then
        printf '%s\n' '검증 전용 Compose 프로젝트 정리에 실패했습니다.' >&2
        if [ "$result" -eq 0 ]; then result=1; fi
    fi
    unset KAVAD_VERIFY_PASSWORD
    exit "$result"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

printf 'Linux 소프트웨어 검증 프로젝트: %s\n' "$project_name"
compose build verify
compose up --detach --wait --wait-timeout 90 postgres redis
# 인자를 전달하면 검증 컨테이너의 명령만 대체한다. 비밀번호 값은 출력하지 않는다.
compose run --rm --no-deps verify "$@"
