#!/usr/bin/env bash
# 맥을 포맷한 상황 시험. DB 볼륨을 통째로 지우고 SSD 백업만으로 되살려 내용이 같은지 본다.
# 진짜 DB를 지우므로 CI에서만 돈다.
set -euo pipefail
[[ "${CI:-}" == true ]] || { echo "CI에서만 돈다(DB 볼륨을 지운다)"; exit 1; }
cd "$(dirname "$0")/../.."
PTAH_HOME="$(mktemp -d)/Ex SSD"
export PTAH_HOME
mkdir -p "$PTAH_HOME"
ptah() { uv run --directory backend ptah "$@"; }
sql() { docker exec -i ptah-postgres psql -U postgres -d ptah -v ON_ERROR_STOP=1 -tA "$@"; }
show() {
    sql -c "SELECT count(*), md5(string_agg(
        t.artist || t.title || t.lyrics_raw || encode(a.art_sha256, 'hex'), ',' ORDER BY t.title))
        FROM track t JOIN album a USING (album_id)"
}

docker compose up -d --wait
ptah up
# 지어낸 20곡. 등록 명령이 생기면 그것으로 넣는다.
sql <<'SQL'
WITH a AS (
  INSERT INTO album (title, art)
  SELECT '앨범' || i, '\xffd8ffe0'::bytea || decode(repeat(md5(i::text), 6000), 'hex')
  FROM generate_series(1, 20) i RETURNING album_id, title
)
INSERT INTO track (album_id, title, artist, duration_ms, source, lyrics_raw, lyrics)
SELECT album_id, replace(title, '앨범', '곡'), '가수', 180000, '애플', '지어낸 ' || title, '지어낸 ' || title
FROM a;
SQL
uv run --directory backend python -c 'from ptah import db, home; print(db.backup(home.find_home()).name)'
before="$(show)"

docker compose down -v
docker compose up -d --wait
ptah up
after="$(show)"
echo "전: $before"
echo "뒤: $after"
[[ "$before" == "$after" && "$after" == 20\|* ]]
