#!/usr/bin/env bash
# 맥을 포맷한 상황 시험. 새 맥에는 열쇠만 있으면 된다(ADR-0011).
# 로컬 Worker(wrangler dev --local)에 곡을 넣은 뒤, 이 맥의 상태 폴더(PTAH_STATE)를 통째로 지우고
# 빈 폴더와 주소(PTAH_URL), 열쇠(PTAH_API_KEY)만으로 다시 붙어 넣은 것이 모두 돌아오는지 본다.
# 진짜 Cloudflare와 진짜 열쇠는 쓰지 않는다. 곡은 지어낸 것이다.
set -euo pipefail
cd "$(dirname "$0")/../.."
root="$PWD"
mkdir -p "$root/.tmp"
work="$(mktemp -d "$root/.tmp/recover.XXXXXX")"
server=""
stop() {
    if [[ -n "$server" ]]; then
        kill -- "-$server" 2>/dev/null || kill "$server" 2>/dev/null || true
        wait "$server" 2>/dev/null || true
    fi
    rm -rf "$work"
}
trap stop EXIT

export WRANGLER_SEND_METRICS=false CI=1
key="recover-key-0123456789abcdef0123456789abcdef"  # 시험용. 진짜 열쇠가 아니다
port="$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
(cd worker && pnpm exec wrangler d1 migrations apply ptah --local --persist-to "$work/cloudflare" >"$work/migrate.log" 2>&1) \
    || { cat "$work/migrate.log"; exit 1; }
set -m  # Worker를 제 프로세스 묶음으로 띄워 끝날 때 함께 끈다
(cd worker && exec pnpm exec wrangler dev --local --ip 127.0.0.1 --port "$port" \
    --persist-to "$work/cloudflare" --var "PTAH_API_KEY:$key" \
    --show-interactive-dev-session=false >"$work/wrangler.log" 2>&1) &
server=$!
set +m
export PTAH_URL="http://127.0.0.1:$port" PTAH_API_KEY="$key"
for _ in $(seq 300); do
    code="$(curl -s -o /dev/null -w '%{http_code}' "$PTAH_URL/usage" || true)"
    [[ "$code" == "401" ]] && break
    sleep 0.3
done
[[ "$code" == "401" ]] || { tail -50 "$work/wrangler.log"; exit 1; }

ptah() { uv run --directory backend ptah "$@"; }
show() {  # 보관함의 곡 전부. 파일은 받아 보아 R2 이름(sha256)과 같은지도 본다(Store.get)
    uv run --directory backend python -c "
import hashlib, json
from ptah import cloud
s = cloud.connect()
rows = []
for r in s.rows('songs'):
    d = s.one('song', track_id=r['track_id'])
    art, sound = s.get(d['art_key']), s.get(d['mp3_key'])
    rows.append([d['artist'], d['title'], d['album'], d['duration_ms'], d['lyrics_raw'],
                 hashlib.sha256(art).hexdigest(), hashlib.sha256(sound).hexdigest()])
rows.sort()
print(len(rows), hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest())
"
}
wanted() {  # 넣은 파일에서 바로 잰 값. 위와 같은 모양이다
    uv run --directory backend python -c "
import hashlib, json, re, sys
from pathlib import Path
root = Path(sys.argv[1])
rows = []
for line in (root / '목록.txt').read_text('utf-8').splitlines():
    m = re.fullmatch(r'(.+)/(.+)//(.+)///(\d+):(\d+)', line)
    title, artist, album, mm, ss = m.groups()
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    rows.append([artist, title, album, (int(mm) * 60 + int(ss)) * 1000,
                 (root / f'{title}.txt').read_text('utf-8'),
                 sha(root / f'{album}.jfif'), sha(root / f'{artist}-{title}.mp3')])
rows.sort()
print(len(rows), hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest())
" "$1"
}

export PTAH_STATE="$work/old mac"
ptah up
uv run --directory backend python tests/fake_inbox.py "$work/고른 파일" 20
ptah add "$work/고른 파일"/* --write
before="$(show)"

rm -rf "$PTAH_STATE"  # 새 맥: 이 맥에 둔 것은 하나도 없다
export PTAH_STATE="$work/new mac"
ptah up
after="$(show)"
want="$(wanted "$work/고른 파일")"
echo "넣은 것: $want"
echo "전: $before"
echo "뒤: $after"
[[ "$before" == "$after" && "$after" == "$want" && "$after" == "20 "* ]]
