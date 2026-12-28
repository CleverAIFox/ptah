# Ptah만의 레시피. justfile 끝의 import? 'project.just'로 읽힌다.

# Cloudflare에 붙어 곡 수와 사용량을 보고, 7일 넘게 쓰지 않은 파일을 치운다. 여러 번 돌려도 된다
up:
    uv run --directory backend ptah up

# Ptah 명령. 파일은 경로로 준다. 예: just ptah add ~/Desktop/넣을곡/* --write, just ptah run, just ptah lyrics,
# just ptah mp3, just ptah export ~/Desktop/내보낸곡, just ptah unverified, just ptah changes, just ptah keep 웬지
ptah *args: up
    @uv run --directory backend ptah "$@"

# 로컬 Worker(wrangler dev --local)까지 쓰는 시험 전부. 진짜 Cloudflare에는 붙지 않는다
test-db:
    uv run --directory backend pytest

# Worker의 시험(D1과 R2는 wrangler의 로컬 흉내)
test-worker:
    cd worker && pnpm exec biome ci . && pnpm exec tsc --noEmit && pnpm run test

# Worker와 표를 Cloudflare에 올린다. 맥에서만 한다(깃액션에는 Cloudflare 열쇠를 넣지 않는다). 먼저 wrangler login
worker-deploy:
    cd worker && pnpm install --frozen-lockfile && pnpm exec wrangler d1 migrations apply ptah --remote && pnpm exec wrangler deploy

# 키체인의 ptah-api-key를 Worker에 넣는다. 값은 표준 입력으로만 넘긴다(출력, 파일, 명령줄 인자에 남기지 않는다)
worker-key:
    python3 scripts/keychain.py run sh -c 'cd worker && printf %s "$PTAH_API_KEY" | pnpm exec wrangler secret put PTAH_API_KEY'
