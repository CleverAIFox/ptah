# Ptah만의 레시피. justfile 끝의 import? 'project.just'로 읽힌다.

# 켜고 준비한다. 새 맥이면 계정을 묻고 SSD의 백업에서 DB를 되살린다. 여러 번 돌려도 된다
up:
    #!/usr/bin/env bash
    set -euo pipefail
    docker info >/dev/null 2>&1 || open -a OrbStack
    for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 1; done
    for name in ptah-db-user ptah-db-password; do
        "${AIND_SECURITY:-security}" find-generic-password -s "$name" >/dev/null 2>&1 \
            || just secret set "$name"
    done
    just secret run docker compose --progress quiet up -d --wait
    just secret run uv run --directory backend ptah up

# 다른 원본 폴더를 쓸 때는 전체 경로로 적는다. 예: just ptah add /Volumes/.../노래raw
#
# Ptah 명령. 예: just ptah run, just ptah add, just ptah add --write, just ptah unverified, just ptah lyrics, just ptah changes, just ptah label, just ptah golden, just ptah keep 웬지
ptah *args: up
    @just secret run uv run --directory backend ptah "$@"

# DB까지 쓰는 시험 전부. ptah_test만 지우고 새로 만든다
test-db: up
    just secret run uv run --directory backend pytest
