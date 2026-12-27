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
show() {
    docker exec ptah-postgres psql -U postgres -d ptah -tAc "SELECT count(*), md5(string_agg(
        t.artist || t.title || t.lyrics_raw || encode(a.art_sha256, 'hex'), ',' ORDER BY t.title))
        FROM track t JOIN album a USING (album_id)"
}

docker compose up -d --wait
ptah up
uv run --directory backend python tests/fake_inbox.py "$PTAH_HOME/노래raw" 20
ptah add --write
before="$(show)"

docker compose down -v
docker compose up -d --wait
ptah up
after="$(show)"
echo "전: $before"
echo "뒤: $after"
[[ "$before" == "$after" && "$after" == 20\|* ]]
