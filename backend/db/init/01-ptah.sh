#!/bin/sh
# PostgreSQL을 처음 켤 때 한 번만 돈다(데이터 폴더가 비어 있을 때). maat의 backend/db/init과 같은 방식이다.
# 바깥 접속은 Ptah 계정만 받는다. 관리 계정 postgres는 컨테이너 안 소켓으로만 들어온다.
# 표는 여기서 만들지 않는다. `ptah up`이 만들거나 백업에서 되살린다.
set -eu

cat > "$PGDATA/pg_hba.conf" <<HBA
local   all              all              trust
host    all              postgres  all    reject
host    ptah,ptah_test   "$PTAH_DB_USER"  all    scram-sha-256
HBA

psql -v ON_ERROR_STOP=1 -v u="$PTAH_DB_USER" -v p="$PTAH_DB_PASSWORD" \
     --username postgres --dbname postgres <<'SQL'
CREATE ROLE :"u" LOGIN PASSWORD :'p';
ALTER DATABASE ptah OWNER TO :"u";
CREATE DATABASE ptah_test OWNER :"u";
SQL
