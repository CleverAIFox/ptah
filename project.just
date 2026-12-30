# Ptah만의 레시피. justfile 끝의 import? 'project.just'로 읽힌다.

# Ptah 명령. 예: just ptah app, just ptah unverified, just ptah verify "가수 - 곡명", just ptah golden,
# just ptah oracle-setup --check, just ptah migrate(표 모양만 맞춤)
ptah *args:
    @uv run --directory backend ptah "$@"

# 오라클 무료 컨테이너까지 쓰는 시험 전부. 진짜 오라클에는 붙지 않는다.
# 컨테이너의 주소와 비밀번호는 PTAH_TEST_ORACLE_DSN, PTAH_TEST_ORACLE_PASSWORD로 준다(없으면 그 시험은 건너뛴다)
test-db:
    uv run --directory backend pytest
