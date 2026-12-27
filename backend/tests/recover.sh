#!/usr/bin/env bash
# 맥을 포맷한 상황 시험. 맥 안의 DB 폴더를 통째로 지우고 SSD 백업만으로 되살려 내용이 같은지 본다.
# DB와 SSD를 모두 임시 폴더에 두므로 진짜 DB와 SSD는 건드리지 않는다.
set -euo pipefail
cd "$(dirname "$0")/../.."
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
export PTAH_HOME="$work/Ex SSD"
export PTAH_DB="$work/Application Support/Ptah/ptah_test.sqlite3"
mkdir -p "$PTAH_HOME"
ptah() { uv run --directory backend ptah "$@"; }
show() {
    uv run --directory backend python -c "
import hashlib
from ptah import db
with db.connect() as c:
    rows = c.execute('SELECT t.artist, t.title, t.lyrics_raw, hex(a.art_sha256)'
                     ' FROM track t JOIN album a USING (album_id) ORDER BY t.title').fetchall()
print(len(rows), hashlib.sha256(repr(rows).encode()).hexdigest())
"
}

ptah up
uv run --directory backend python tests/fake_inbox.py "$PTAH_HOME/노래raw" 20
ptah add --write
before="$(show)"

rm -rf "$work/Application Support"  # 새 맥: DB가 없다
ptah up
after="$(show)"
echo "전: $before"
echo "뒤: $after"
[[ "$before" == "$after" && "$after" == "20 "* ]]
