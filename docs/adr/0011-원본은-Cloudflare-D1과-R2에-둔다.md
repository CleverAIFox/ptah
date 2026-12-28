---
status: superseded by ADR-0013
date: 2026-12-28
decision-makers: CleverAIFox
---

# 원본은 Cloudflare D1과 R2에 둔다

ADR-0009(맥 안의 SQLite 파일 하나, 제안)를 대신한다. ADR-0009의 상태는 `superseded by ADR-0011`로 둔다. ADR-0005의 백업·복구와 ADR-0010의 일부가 바뀐다(아래 「바뀌는 결정」). 사용자 결정(2026-12-28)이다.

## 맥락과 문제

ADR-0009는 원본을 맥 안의 SQLite 파일 하나에 두고 SSD에 백업했다. 그러면 원본이 한 기기에만 있다. 맥을 잃거나 SSD를 잃으면 함께 잃기 쉽고, 다른 곳에 복사하는 것은 백업이지 원본을 관리하는 것이 아니다. mp3와 앨범아트도 SSD에만 있다. 원본을 한 기기 밖의 관리되는 저장소에 두되, 돈이 들지 않아야 한다.

## 결정 동인

- 원본이 맥과 SSD 밖에 있다. 맥과 SSD에는 원본도 백업도 두지 않는다.
- 무료 요금제 안에서 끝난다. 넘을 것 같으면 앱이 먼저 막는다.
- 들어오는 사람은 사용자 한 명이다. 열쇠 없이는 아무것도 보이지 않는다.
- 다섯 단계 검사(넣기 전, 저장할 때, 확인 도장, 가사, mp3 다시 읽기)를 하나도 줄이지 않는다.
- 잘못 지운 것을 되돌릴 길이 있다.

## 고려한 선택지

- 맥 안의 SQLite 파일 하나 + SSD 백업(ADR-0009)
- Cloudflare D1(표기, 가사) + R2(mp3, 앨범아트), Worker 하나를 거침
- 다른 회사의 무료 DB와 저장소를 따로(예: 관리형 Postgres + S3 호환 저장소)

## 결정

선택: "D1 + R2, Worker 하나를 거침". 이유: 한 회사의 무료 요금제 안에서 DB, 파일, 그 앞의 문을 다 갖는다. D1은 SQLite라 지금의 표와 검사를 거의 그대로 옮긴다. D1은 최근 7일의 어느 시점으로든 되돌릴 수 있다(Time Travel).

- **길**: 앱 → Worker 하나 → D1, R2. 앱이 D1이나 R2에 바로 붙지 않는다. Worker 코드는 이 저장소 `worker/`에 TypeScript로 두고, 표의 모양은 D1 마이그레이션 파일로 관리하며, wrangler로 맥에서 올린다. GitHub Actions에는 Cloudflare 키를 넣지 않는다.
- **열쇠**: 모든 주소가 `Authorization` 열쇠(`ptah-api-key`)를 요구한다. 틀리면 아무 정보도 주지 않는다. R2 버킷은 공개로 열지 않는다. 앨범아트도 앱의 로컬 서버를 거쳐 받고, 화면 코드(JS)에는 열쇠가 가지 않는다. 열쇠는 사용자가 정해 키체인에 넣는다(aind ADR-0014).
- **검사의 자리**: 지금 파이썬이 등록한 함수(`nfc`, `ptah_lower`, `sha256`)는 D1에 없다. 막는 것마다 D1의 CHECK·유일 색인·트리거가 막는지 Worker가 막는지 정해 표로 적고, 전부 시험한다. DB에 쓰는 문은 Worker 하나다. 대소문자를 무시한 가수+곡명 중복은 정규화한 값을 칸에 저장하고 유일 색인을 건다. 한 곡을 넣거나 고치는 일은 D1 `batch()` 하나로 묶는다. D1은 batch를 SQLite 트랜잭션 하나로 돌리고, 하나가 실패하면 아무것도 바뀌지 않는다.
- **파일**: 앨범아트와 mp3는 내용의 sha256을 이름으로 R2에 둔다. D1에는 그 이름, 크기, 형식만 적는다. 올릴 때 R2의 `sha256` 확인으로 깨진 파일을 거부하고, 같은 이름을 덮어쓰지 않는다. R2에 먼저 올려 확인한 뒤 D1에 적는다. 아무 곡도 가리키지 않게 된 파일은 7일 뒤에 지운다. D1을 7일 안의 시점으로 되돌려도 그때의 파일이 있게 하려는 것이다. 앱이 켜질 때 치우고, 따로 도는 일정은 두지 않는다.
- **mp3**: 넣을 때 고른 mp3를 R2에 올리고, 완성하면 완성본으로 바꾸며 원본은 위 규칙으로 치운다. 표기나 가사를 고치면 완성본의 태그만 다시 쓰고, 소리 부분이 바뀌지 않았는지 지금처럼 검사한다.
- **돈**: R2에 9GB가 넘으면 앱이 알리고, 9.8GB를 넘길 올리기는 막는다. 사용자가 "넘겨도 돼요"를 골라야 계속한다. Workers의 R2 API로는 계정 전체 사용량을 읽을 수 없어, 이 버킷에 올린 파일의 크기 합(D1에 적은 크기)을 센다. 같은 계정의 다른 버킷은 세지 않는다.
- **끊겼을 때**: 인터넷이 없거나 Worker가 답하지 않으면 "인터넷에 연결되지 않았어요"와 다시 시도 버튼을 보인다. 앱이 죽거나 빈 보관함처럼 보이지 않는다. 맥에 사본을 만들어 해결하지 않는다.
- **시험**: CI는 wrangler의 로컬 D1과 R2에 지어낸 곡으로 돈다. 진짜 Cloudflare에 붙지 않는다.

### 막는 것의 자리

D1은 표가 스스로 막고, D1에 없는 함수가 필요한 것만 Worker가 막는다. 앱(파이썬)은 이름과 값만 보낸다. 시험은 `worker/test/schema.test.ts`(막는 것마다 Worker로 한 번, D1에 바로 한 번)와 `worker/test/worker.test.ts`에 있다.

| 막는 것 | 막는 곳 | 어떻게 |
| --- | --- | --- |
| 이름 칸의 빈 값, 앞뒤 공백, 제어 문자, 숨은 공백(U+00A0, U+200B~200F, U+2028, U+2029, U+FEFF) | D1, Worker | CHECK의 `trim`과 GLOB. Worker도 같은 문자를 먼저 거부한다 |
| 한글 자모 분리(NFD) | D1, Worker | CHECK가 U+1100~U+11FF를 막는다. 나머지 NFC 검사(예: é의 분리)는 Worker가 `normalize("NFC")`로 한다 |
| 가사의 줄 끝 공백, 탭, CR, 숨은 공백, 두 칸 공백, 빈 줄 셋, 앞뒤 줄바꿈 | D1 | `lyrics_is_clean` CHECK. NFC는 Worker |
| 연주곡이 아니면 가사가 비지 않는다 | D1 | `instrumental_has_no_lyrics` CHECK |
| 가수+곡명은 대소문자를 무시하고 하나 | D1, Worker | Worker가 `title_key`, `artist_key`를 만들어(파이썬 `str.lower`와 모든 코드 포인트에서 같다) 넣고, D1의 유일 색인이 막는다. 앱이 보낸 열쇠는 받지 않는다. 열쇠에 대문자가 있으면 CHECK가 막는다 |
| 길이 30초~30분, 출처 애플·벅스, 판정 넷, 칸의 종류 | D1 | CHECK와 STRICT 표 |
| 적은 길이와 mp3 길이는 1초 미만 차이 | D1 | `length_matches_mp3` CHECK. 길이와 mp3는 한 문장에서 바꾼다 |
| 곡은 앨범이, 앨범과 곡은 R2의 파일이 있어야 한다. 쓰는 파일과 곡이 있는 앨범은 지우지 못한다 | D1 | 외래 키 |
| 표기를 고치면 확인 도장이 지워진다 | D1 | `track_clear_verified` 트리거 |
| 번호는 1부터 빈틈없이, 빈 번호부터, 나중에 바꾸지 않는다 | D1 | 트리거 넷과 `free_*_id` 뷰 |
| 완성본은 넣은 mp3와 소리 지문이 같고 태그 지문이 있다 | D1, 앱 | `finish_mp3`가 지문이 같을 때만 바꾸고, `done_has_tags` CHECK. 소리와 태그는 앱이 다시 읽어 본다 |
| 한 곡은 전부 되거나 전부 안 된다 | D1 | `batch()` 하나 |
| 목록에 없는 SQL, 모르는 값, 빠진 값, 종류가 틀린 값 | Worker | `catalogue.ts`에 이름과 값의 종류를 적고 `check.ts`가 먼저 본다 |
| 열쇠가 없거나 틀리면 아무것도 알려 주지 않는다 | Worker | 빈 401. 지문끼리 시간 차 없이 견준다 |
| 파일 이름은 내용의 sha256, 덮어쓰지 않음, 형식은 내용으로 | Worker, R2 | `put()`의 `sha256`과 `If-None-Match: *`. 앞 바이트로 JPEG, PNG, mp3를 가리고 아니면 지운다 |
| 9.8GB를 넘기는 올리기 | Worker | "넘겨도 돼요"(`X-Ptah-Over`) 없이는 409 |

### 바뀌는 결정

- **ADR-0005(포맷 뒤 복구)**: SSD의 백업과 "DB가 없으면 SSD의 가장 새 백업에서 되살린다"가 없어진다. 원본이 Cloudflare에 있으므로 새 맥에서는 앱을 깔고 열쇠만 넣으면 보관함이 그대로 보인다. 잘못 바꾼 것은 D1 Time Travel로 7일 안의 시점에 되돌린다. "깨진 백업이나 빈 DB로 조용히 시작하지 않는다"는 "Worker가 답하지 않으면 빈 보관함 대신 연결 안 됨을 보인다"로 이어진다. ADR-0005의 본문은 고치지 않는다.
- **ADR-0010(맥 앱)**: "인터넷 없이 돈다"가 바뀐다. 로고와 글꼴은 여전히 앱 안에 있지만, 보관함은 인터넷이 있어야 보인다. "한 프로세스가 창, 서버, DB를 갖는다"는 "한 프로세스가 창과 로컬 서버를 갖고, DB와 파일은 Worker 너머에 있다"로 바뀐다. 창을 닫으면 다 끝나고 남는 프로세스가 없다는 것은 그대로다.
- **ADR-0009**: 이 ADR이 대신한다.

옛것은 어떻게?: 3(기계가 정확히 바꿀 수 있는 것). 맥의 SQLite 100곡, 95앨범, 교정 기록과 SSD `노래`의 완성 mp3를 `.tmp/`의 일회용 스크립트로 옮기고, 모든 표의 줄 수와 모든 칸, R2의 모든 파일의 sha256을 대조한 뒤에만 옛 저장(SQLite, SSD 백업, PostgreSQL 볼륨)을 지운다(사용자 승인, 2026-12-28).

### 결과

- 좋은 점: 원본이 맥과 SSD 밖에 있다. 새 맥에서 할 일은 앱을 깔고 열쇠를 넣는 것이다. 맥에 켜 둘 것이 여전히 없다.
- 나쁜 점: 인터넷이 없으면 보관함을 볼 수 없다.
- 나쁜 점: 되돌릴 수 있는 것은 최근 7일뿐이다. 7일이 지나 알아챈 잘못은 되돌리지 못한다. 사본을 따로 두지 않는 것은 사용자 결정이다.
- 나쁜 점: R2를 켜려면 Cloudflare에 결제 수단을 등록해야 하고, 무료 한도를 넘은 사용량은 자동으로 청구된다. Cloudflare 쪽에 쓰는 돈의 상한을 거는 기능은 찾지 못했다. 그래서 앱이 9.8GB에서 막는다.
- 나쁜 점: 검사의 일부가 SQLite 함수에서 Worker 코드로 옮겨 간다. DB에 쓰는 문이 Worker 하나라서 지켜진다.

### 확인 방법

- `worker/`의 시험이 wrangler 로컬 D1·R2에서, 막는 것마다 하나씩 돈다.
- 옮긴 뒤 모든 표와 파일의 대조 결과를 옮기는 PR에 적는다.
- `recover.sh`: 새 맥(빈 홈 폴더)에서 열쇠만 넣으면 보관함이 그대로 보이는지 로컬 Worker로 본다.

## 추가 정보

2026-12-28에 Cloudflare 공식 문서에서 다시 확인한 무료 한도:

- R2: 저장 10 GB-month, Class A 100만 회, Class B 1,000만 회(한 달), 내보내기 무료. 한 번에 올리는 파일 5 GiB까지. `put()`의 `sha256`으로 받은 내용을 확인하고, `onlyIf`로 조건부 쓰기를 한다. https://developers.cloudflare.com/r2/pricing/ , https://developers.cloudflare.com/r2/platform/limits/ , https://developers.cloudflare.com/r2/api/workers/workers-api-reference/
- D1(Workers Free): DB 하나 500 MB, 계정 5 GB, 한 칸 2 MB, 쿼리당 매개변수 100개, SQL 한 문장 100 KB, 하루 읽기 500만 줄, 쓰기 10만 줄. Time Travel 최근 7일. 무료 한도를 넘으면 청구되지 않고 오류가 난다. https://developers.cloudflare.com/d1/platform/limits/ , https://developers.cloudflare.com/d1/platform/pricing/ , https://developers.cloudflare.com/d1/reference/time-travel/ , https://developers.cloudflare.com/d1/worker-api/d1-database/
- Workers Free: 요청당 CPU 10 ms, 하루 10만 요청, 요청 본문 100 MB, 메모리 128 MB, 요청당 하위 요청 50개. https://developers.cloudflare.com/workers/platform/limits/
- R2 결제: R2 시작 쪽은 "Complete the checkout flow to add an R2 subscription"이라 적고, 청구 정책은 사용량 요금을 등록한 결제 수단에 매달 청구한다고 적는다. https://developers.cloudflare.com/r2/get-started/ , https://developers.cloudflare.com/billing/understand/billing-policy/
- 실제 D1에서 확인함(2026-12-28): 시험용 DB에 같은 마이그레이션을 올리고 28가지를 넣어 보았다. CHECK의 GLOB(제어 문자, 숨은 공백, 한글 자모 분리, 가사 규칙), STRICT 표의 종류 검사, 유일 색인, 외래 키, 번호와 도장 트리거가 모두 기대한 까닭으로 막거나 통과시켰다.
- 근거 노트: 노트 없음. Cloudflare 공식 문서가 vault 「자료 고르기」 기준에 맞는지 vault 이슈로 묻는다.

## 면접 한 문장

원본이 한 기기에만 있으면 잃기 쉬워서 표기와 가사는 D1, 파일은 R2에 두고 Worker 하나를 문으로 세웠으며, 무료 한도 안에서 돌도록 앱이 먼저 막고, 실수는 D1의 7일 되돌리기로 푼다.
