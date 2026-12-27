# Ptah만의 레시피. justfile 끝의 import? 'project.just'로 읽힌다.

# DB를 준비한다. 새 맥이면 SSD의 마지막 백업에서 되살린다. 여러 번 돌려도 된다
up:
    uv run --directory backend ptah up

# 다른 원본 폴더를 쓸 때는 전체 경로로 적는다. 예: just ptah add /Volumes/.../노래raw
#
# Ptah 명령. 예: just ptah run, just ptah add, just ptah add --write, just ptah unverified, just ptah lyrics, just ptah changes, just ptah label, just ptah golden, just ptah keep 웬지
ptah *args: up
    @uv run --directory backend ptah "$@"

# DB까지 쓰는 시험 전부. 시험마다 임시 폴더의 ptah_test.sqlite3를 쓴다
test-db:
    uv run --directory backend pytest
