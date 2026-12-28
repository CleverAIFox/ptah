# PROJECT.md

ptah의 맥락이다. 에이전트는 [AGENTS.md](AGENTS.md)의 공통 규칙과 함께 이 파일을 읽는다.

이 파일은 프로젝트가 소유한다. 템플릿 갱신 때 덮어쓰지 않는다. 모든 저장소에 맞는 규칙은 여기가 아니라 aind 템플릿의 AGENTS.md에 올린다.

## 목적

내 mp3 1,004곡의 표기, 가사, 앨범아트를 한 기준으로 맞춘다. 손으로 하던 태그 입력을 DB와 자동 쓰기로 바꾸고, 결과를 검사한다. 원본(표기, 가사, mp3, 앨범아트)은 Cloudflare에 둔다(ADR-0011).

## 용어

| 말 | 뜻 |
| --- | --- |
| 기존 음원 | SSD의 `media/music`에 있는 옛 1,004곡. 프로그램이 읽지도 쓰지도 않는다 |
| 넣을 파일 | 사용자가 그때그때 고르거나 놓는 노래 목록(txt), 가사(txt), mp3, 앨범아트. 폴더 이름에 기대지 않는다 |
| 노래 목록 | `곡명/가수//앨범///분:초` 줄의 글. 파일 이름이 아니라 줄 모양으로 알아본다 |
| 등록 | 넣을 파일을 곡마다 짝지어 R2에 올리고 D1에 넣는 일. 안 맞는 곡이 하나라도 있으면 아무것도 넣지 않는다 |
| 내보내기 | 완성된 mp3를 고른 폴더로 받는 일. 받은 파일의 sha256을 R2와 견준다 |
| 다듬기 | 가사의 띄어쓰기와 줄을 분석기로 맞추고, 틀린 글자를 모델이 고치는 일. 코드가 지나친 수정을 막는다 |
| 편집 | DB 값을 mp3 태그에 써서 완성본을 R2에 두는 일 |
| 검사 | 완성된 파일을 다시 읽어 DB와 견주는 일 |
| 확인 도장 | 옮긴 값을 정답과 견줬다는 표시(`track.verified_at`). 없으면 완성하지 않는다 |
| 판정 | Gemma가 고친 말이 맞는지 다른 회사의 모델이 답하는 것. 맞음, 틀림, 모름. 분명히 틀린 표기를 고친 것은 묻지 않고 규칙으로 둔다 |
| 골든셋 | 사람이 맞다, 틀리다를 정한 낱말 짝. 규칙이나 모델을 바꿀 때마다 다시 재는 데만 쓴다 |
| 볼 것 | 프로그램이 혼자 끝내지 못해 사람이 봐야 하는 곡 |
| 출처 | 곡명, 아티스트, 앨범, 길이를 베껴 온 곳. 기본은 애플, 사용자가 말한 곡만 벅스 |

## 흐름

```text
넣을 파일 → 등록 → 확인 → 다듬기 → 판정 → 편집 → 검사 → 내보내기
            └────────┴────────┴──────┴→ 볼 것
```

앱 → Worker 하나(`worker/`) → D1(표기, 가사), R2(mp3, 앨범아트). 앱은 D1이나 R2에 바로 붙지 않고, 화면은 열쇠를 모른다. 맥과 SSD에는 원본도 백업도 두지 않는다. D1은 7일 안의 어느 때로든 되돌릴 수 있다(Time Travel). 맥에는 차례 잠금 파일만 둔다(`~/Library/Application Support/Ptah/`).

## 구조

| 경로 | 일 |
| --- | --- |
| `backend/` | Python. 등록, 다듬기, 편집, 검사, 내보내기, 화면 서버 |
| `worker/` | Cloudflare Worker(TypeScript). D1 표 모양(`migrations/`), 돌리는 SQL 전부(`src/catalogue.ts`), 값 검사 |
| `frontend/` | 화면. React + TypeScript + Vite |
| `docs/c4/ptah.c4` | 큰 그림 |

## 이 저장소만의 규칙

- mp3, 가사, 앨범아트, 노래 목록, 실제 곡 이름은 저장소, 이슈, CI에 올리지 않는다. 시험에는 지어낸 값만 쓴다.
- 임시 스크립트와 중간 파일은 `.tmp/`에만 둔다. 저장소 밖(SSD, 홈 폴더, `/tmp`)에 만들지 않는다. 남겨야 하면 커밋한다(사용자 지시, 2026-12-28). `just sync`가 `.tmp/`를 비우므로 PR 사이에 남길 것은 두지 않는다.
- 넣을 파일은 읽기만 한다. SSD의 `media/music`, `노래raw`, `노래`는 프로그램이 지우거나 고치지 않는다.
- mp3 길이와 적은 길이의 차이는 1초 미만이어야 한다. 딱 1초도 안 된다.
- 화면과 명령줄은 같은 함수를 부른다.
- 시험은 로컬 Worker(`wrangler dev --local`)의 D1, R2 흉내만 쓴다. CI는 진짜 Cloudflare에 붙지 않고, 깃액션에 Cloudflare 열쇠를 넣지 않는다.
- 서버는 `127.0.0.1`에만 연다. 다른 곳에서 온 쓰기 요청과 JSON이 아닌 쓰기 요청은 거부한다.
- 화면은 왼쪽 메뉴, 가운데 목록, 오른쪽 패널이다(ADR-0012). 쓰는 사람은 맥 앱 `Ptah.app`으로 연다(ADR-0010). 앱 하나가 창과 서버(127.0.0.1:8433)를 갖고, 창을 닫으면 다 끝난다. 인터넷이 끊기면 "인터넷에 연결되지 않았어요"와 다시 해 보기를 보인다. 저장소에서는 `cd frontend && pnpm run build` 뒤 `just ptah app`(창) 또는 `just ptah serve`(브라우저, `http://127.0.0.1:8433`)로 연다. 앱은 `v*` 태그를 올리면 release.yml이 맥 러너에서 만들어 릴리스에 올린다. 개발 중에는 서버를 `PTAH_DEV_ORIGIN=http://localhost:5173`으로 켜고 `pnpm dev`를 쓴다.
- 과금되는 서비스와 중국 모델을 쓰지 않는다. Cloudflare는 무료 한도 안에서만 쓴다. R2가 9GB를 넘으면 알리고, 9.8GB를 넘기는 올리기는 사용자가 "넘겨도 돼요"를 고를 때만 한다.
- 규칙이나 지시문을 바꿔 결과가 달라지면 그 파일의 판 번호를 1 올린다. 전체 곡이 다시 처리된다.

## 언제 무엇이 도나

막는 것과 알리는 것은 aind ADR-0011을 따른다. 이 저장소만의 일정(cron)은 두지 않는다. 곡을 넣을 때만 할 일이 생긴다.

| 때 | 하는 일 | 막나 |
| --- | --- | --- |
| 커밋 | 비밀값, 코드 형식(템플릿의 훅) | 막는다 |
| PR | 시험(로컬 Worker), Worker 시험, 골든셋의 띄어쓰기, 새 맥 복구 | 막는다 |
| 명령이나 버튼 | 등록, 가사, 판정, mp3, 내보내기 | 확인 도장과 판정이 없으면 넘어가지 않는다 |
| 앱을 켤 때 | 아무 곡도 가리키지 않은 지 7일이 지난 R2 파일을 지운다 | 인터넷이 없으면 다음에 한다 |
| 지시문이나 모델을 바꿀 때 | `just ptah golden`(맥에서 손으로) | 전보다 나빠지면 바꾸지 않는다 |
| 매일 | Renovate(aind가 돌린다) | 필수 검사를 따른다 |

## 통합 시험

`integration` 룰셋(`.github/ruleset-integration.json`)이 필수 검사 `integration`과 `worker`를 건다. `integration`은 로컬 Worker까지 쓰는 전체 시험과 새 맥 복구(`backend/tests/recover.sh`: 열쇠만 있으면 모든 곡이 보인다)를 돌리고, `worker`는 Worker의 시험을 돌린다. 템플릿이 덮어쓰는 `main` 룰셋과 따로 둔다. 처음 적용은 `gh api -X POST repos/{owner}/{repo}/rulesets --input .github/ruleset-integration.json`, 바꿀 때는 `gh api -X PUT repos/{owner}/{repo}/rulesets/<번호> --input .github/ruleset-integration.json`이다.

## Cloudflare

Worker 이름은 `ptah`, D1은 `ptah`, R2 버킷은 `ptah-files`다(`worker/wrangler.jsonc`). 버킷은 공개하지 않는다. 올리기는 맥에서만 한다.

1. `cd worker && pnpm exec wrangler login`(사용자가 브라우저로 한다)
2. 처음 한 번 `pnpm exec wrangler d1 create ptah`, `pnpm exec wrangler r2 bucket create ptah-files`. 받은 D1 번호를 `wrangler.jsonc`에 적는다
3. `just worker-deploy`(표를 맞추고 Worker를 올린다). 받은 주소를 `backend/src/ptah/cloud.py`의 `URL`에 적는다
4. 열쇠: 사용자가 `just secret set ptah-api-key`로 키체인에 넣은 뒤 `just worker-key`. 값은 표준 입력으로만 넘긴다

새 맥에서는 앱을 깔고 `just secret set ptah-api-key`만 하면 된다. D1을 되돌릴 때는 `pnpm exec wrangler d1 time-travel restore ptah --timestamp=<때>`(7일 안)를 쓴다.
