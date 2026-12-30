# Ptah 데이터 모델

원본은 오라클 하나다(ADR-0013, ADR-0014). 곡 정보, 가사, 앨범아트, 플레이리스트는 Autonomous AI Database에, 완성 mp3는 Object Storage에 있다. 이 문서가 표의 원본이다. 표를 바꾸려면 먼저 이 문서를 고치고 사용자 승인을 받은 뒤 마이그레이션(`db/migrations/`)을 쓴다. 순서는 개념 → 논리 → 물리 → 사용자 승인 → 마이그레이션 → 코드다.

양식은 aind 데이터 모델링 가이드(CleverAIFox/aind#173, 만드는 중)를 기다리지 않고 그 이슈의 양식대로 먼저 썼다.

## 1. 개념

관계 문장:

- 앨범 하나에 곡이 여럿 있다. 곡 하나는 앨범 하나에 든다. 앨범아트는 앨범의 것이다.
- 플레이리스트와 곡은 다대다다. 한 플레이리스트 안에서 곡마다 순서가 있다.
- 수정 한 번(변경 묶음)에 곡이 여럿 바뀔 수 있다. 되돌리려고 곡마다 바뀌기 전 값을 남긴다.
- 곡 하나에 가사를 고친 곳이 여럿 있다. 수정이 가사를 바꾸면 옛 교정 기록은 그 수정(변경 묶음)에 딸려 남는다.
- 곡을 추가한 묶음(배치)은 DB에 남기지 않는다. 추가한 때는 곡의 `created_at`이다.
- 고치지 말 말은 어느 곡에도 딸리지 않는다.
- 가수의 다른 이름(별칭) 하나는 쓸 이름 하나를 가리킨다. 어느 곡에도 딸리지 않는다(ADR-0015).
- 수정 한 번이 별칭 여럿의 쓸 이름을 바꿀 수 있다. 되돌리려고 별칭마다 바뀌기 전 쓸 이름을 남긴다.

```mermaid
erDiagram
  ALBUM ||--o{ TRACK : "담는다"
  PLAYLIST ||--o{ PLAYLIST_TRACK : "순서대로 담는다"
  TRACK ||--o{ PLAYLIST_TRACK : "담긴다"
  TRACK ||--o{ LYRICS_EDIT : "고친 곳"
  CHANGE_SET ||--|{ TRACK_CHANGE : "바뀐 곡"
  TRACK ||--o{ TRACK_CHANGE : "바뀌기 전 값"
  ALBUM ||--o{ TRACK_CHANGE : "바뀌기 전 앨범"
  CHANGE_SET ||--o{ LYRICS_EDIT : "밀어낸 옛 교정"
  CHANGE_SET ||--o{ ARTIST_ALIAS_CHANGE : "바뀐 별칭"
  ARTIST_ALIAS ||--o{ ARTIST_ALIAS_CHANGE : "바뀌기 전 쓸 이름"
  LYRICS_KEEP
```

가수는 표로 나누지 않는다. 출처 표기를 그대로 둔다("성시경, 아이유"는 한 글자열이다). 목록을 컬럼 하나에 넣지 않고 JSON 컬럼을 쓰지 않는다. 별칭 표(`artist_alias`)도 가수 표가 아니다. 들어온 이름 하나(한 사람이나 한 팀)를 어느 표기로 쓸지만 기억한다. `가, 나` 같은 묶음은 넣지 않는다.

## 2. 논리

표마다 네 물음에 답한다: 한 행은 무엇인가, 무엇으로 구별하나, 이 값은 키에 딸린 값인가, 같은 값이 다른 곳에도 있으면 원본은 어디인가.

| 표 | 한 행은 | 구별 | 키에 딸린 값 | 같은 값이 다른 곳에 있으면 |
| --- | --- | --- | --- | --- |
| `album` | 앨범 하나(이름과 그림의 짝) | `album_id`. 자연 키는 (`title`, `art_sha256`) | 이름, 그림, 그림 형식, 그림 지문 | 그림은 mp3의 APIC와 백업에도 있다. 원본은 여기 |
| `track` | 곡 하나 | `track_id`. 자연 키는 지우지 않은 곡의 (가수, 곡명), 대소문자 무시 | 표기 넷, 출처, 가사, 도장, 완성 mp3의 위치와 지문 | mp3의 태그는 이 표로 만든 결과물이다. 원본은 여기 |
| `playlist` | 플레이리스트 하나 | `playlist_id`. 자연 키는 `name` | 이름 | 없음 |
| `playlist_track` | 어느 플레이리스트의 어느 곡이 몇 번째인지 | (`playlist_id`, `track_id`) | `position` | 없음 |
| `lyrics_edit` | 가사를 고친 곳 하나 | `edit_id` | 줄 번호, 바꾸기 전과 뒤, 적용 여부, 판정, 밀어낸 수정 | 없음. `change_set_id`가 널이면 지금 가사의 기록, 값이 있으면 그 수정이 밀어낸 옛 기록이다 |
| `lyrics_keep` | 고치지 말 말 하나 | `word` | 없음 | 없음 |
| `change_set` | 한 번의 수정이나 삭제 | `change_set_id` | 종류, 때, 되돌린 때 | 없음 |
| `track_change` | 그 수정에서 한 곡의 바뀌기 전 값 | (`change_set_id`, `track_id`) | 바뀌기 전 표기, 앨범, 가사, 도장, mp3 | 지금 값은 `track`. 이것은 되돌리기용 옛 값이다 |
| `artist_alias` | 들어온 가수 이름 하나와 쓸 이름 | `alias_key`(비교용 이름) | 들어온 표기 `alias`, 쓸 이름 `artist`, 적은 때 | 쓸 이름은 곡의 `track.artist`에도 있다. 곡의 원본은 `track`, 이 표는 다음에 들어올 이름을 어떻게 쓸지의 원본이다 |
| `artist_alias_change` | 어느 수정이 바꾼 쓸 이름의 옛 값 | (`change_set_id`, `alias_key`) | 바뀌기 전 `artist` | 지금 값은 `artist_alias`. 이것은 되돌리기용 옛 값이다 |
| `schema_migration` | 적용한 마이그레이션 하나 | `version` | 파일 지문, 적용한 때 | 파일은 저장소 `db/migrations/` |

- `file` 표는 없앤다(ADR-0011의 D1에는 있었다). 앨범아트는 `album`에, mp3의 위치와 지문은 `track`에 딸린다.
- 앨범아트나 앨범명을 바꾸면 앨범 행을 고치지 않는다. 맞는 앨범 행을 찾거나 새로 만들고 곡의 `album_id`를 바꾼다. 그래야 `track_change`의 옛 `album_id`로 되돌릴 수 있다.
- 가리키는 곡도 `track_change`도 없는 앨범은 지운다. `track_change`가 7일 남으므로 실제로는 7일 뒤다.
- 삭제는 `deleted_at`을 적는다. 7일 뒤 행과 mp3를 함께 완전히 지운다. 그때까지 플레이리스트의 행은 두지만 화면에는 보이지 않는다.
- 곡·앨범 번호(`track_id`, `album_id`)는 자동 번호다. 지운 번호를 다시 쓰지 않고, 사용자에게 보이지 않는다(화면, 알림, 오류 글, 내려받는 파일 이름, 명령줄 출력). 서버와 화면 사이의 내부 값으로만 쓴다.
- 가사를 바꾸는 수정은 옛 `lyrics_edit` 행을 지우지 않고 그 행에 수정의 `change_set_id`를 적는다. 되돌리면 지금 기록을 지우고 옛 행의 번호를 비운다. 지금 기록을 읽는 조회는 `change_set_id`가 널인 것만 본다.
- 별칭: "다른 가수예요"라고 답하면 `artist`에 들어온 이름을 그대로 적는다(다시 묻지 않으려고). 보관함의 가수를 고르지 않고 새 가수로 넣은 이름은 적지 않는다. 답은 새 곡을 저장하는 트랜잭션에서 적는다.
- 앱에서 가수 한 명의 표기를 고쳐 지우지 않은 곡에 옛 표기가 하나도 남지 않으면, 같은 트랜잭션에서 그 표기를 쓸 이름으로 둔 별칭의 `artist`를 새 표기로 바꾸고 옛 값을 `artist_alias_change`에 남긴다. 되돌리면 옛 값으로 돌리고 그 행을 지운다.
- 되돌리기는 7일 안의 `change_set`에만 된다. 7일이 지난 `change_set`과 `track_change`는 지운다. 어느 곡도, 어느 `track_change`도 가리키지 않는 mp3 객체는 지운다.

### 원본과 파생물

| 값 | 원본 | 파생물(원본에서 다시 만든다) |
| --- | --- | --- |
| 표기 넷, 출처, 가사, 도장 | `track` | mp3 태그(TIT2, TPE1, TALB, USLT, TSO*), 백업의 `track.jsonl` |
| 앨범아트 | `album.art` | mp3의 APIC, 화면의 메모리 속 그림, 백업 파일 |
| 완성 mp3 | Object Storage의 객체(`track.mp3_key`) | 백업 파일. 소리 부분은 처음 넣은 mp3와 같아야 한다(`sound_sha256`) |
| 대소문자 무시 열쇠 | `title`, `artist` | `title_key`, `artist_key`(파이썬 `str.lower`) |
| 표 전체 | 오라클 | 허깅페이스 백업(manifest, 표마다 JSON Lines) |

소리 데이터는 DB에 넣지 않는다. 완성 mp3는 DB로 만든 결과물이고, 재생과 다운로드는 그 파일을 그대로 쓴다.

## 3. 물리(오라클 26ai)

시험: `db/tests/`가 오라클 공식 무료 컨테이너(`container-registry.oracle.com/database/free`, 가벼운 판)에서 막는 것마다 하나씩 돈다. 아래 「확인함」은 2026-12-28에 그 컨테이너(23.26.4, AL32UTF8)에서 본 것이다.

### 타입

| 표 | 컬럼 | 타입 | 널 | 제약 |
| --- | --- | --- | --- | --- |
| `album` | `album_id` | `NUMBER(10)` | 아님 | PK. 자동 번호 |
| | `title` | `VARCHAR2(1000 CHAR)` | 아님 | 이름 규칙 |
| | `art` | `BLOB` | 아님 | 길이 > 0 |
| | `art_mime` | `VARCHAR2(20)` | 아님 | `image/jpeg`, `image/png` |
| | `art_sha256` | `CHAR(64)` | 아님 | 소문자 16진수 64자. (`title`, `art_sha256`) 유일 |
| `track` | `track_id` | `NUMBER(10)` | 아님 | PK. 자동 번호 |
| | `album_id` | `NUMBER(10)` | 아님 | FK `album`, 인덱스 |
| | `title`, `artist` | `VARCHAR2(1000 CHAR)` | 아님 | 이름 규칙 |
| | `title_key`, `artist_key` | `VARCHAR2(1000 CHAR)` | 아님 | `= LOWER(값)`, 비지 않음 |
| | `duration_ms` | `NUMBER(10)` | 아님 | 30,000~1,800,000 |
| | `source` | `VARCHAR2(10)` | 아님 | `애플`, `벅스` |
| | `lyrics_raw` | `CLOB` | 널 | 붙여 넣은 원본. 널이면 연주곡 |
| | `lyrics` | `CLOB` | 널 | mp3에 들어갈 가사. 널이면 연주곡. 가사 규칙 |
| | `lyrics_made` | `VARCHAR2(400)` | 널 | 무엇으로 다듬었나 |
| | `verified_at` | `TIMESTAMP(6)` | 널 | 확인 도장(UTC) |
| | `mp3_key` | `CHAR(64)` | 아님 | 완성 mp3 객체 이름(내용의 sha256), 인덱스 |
| | `mp3_bytes` | `NUMBER(12)` | 아님 | > 0. 용량 셈에 쓴다 |
| | `mp3_ms` | `NUMBER(10)` | 아님 | `abs(duration_ms - mp3_ms) < 1000` |
| | `mp3_tags` | `CHAR(64)` | 아님 | 완성본에 쓴 태그 값의 지문. 만드는 방법의 판(`MP3_VERSION`)이 들어 있어 판이 오르면 다시 만든다 |
| | `sound_sha256` | `CHAR(64)` | 아님 | 소리 부분(태그 뺀) 지문. 첫 프레임 Xing/Info 머리말의 인코더 이름표 9바이트와 머리말 CRC 2바이트는 0으로 보고 셈한다(이름표가 LAME, Lavf, Lavc로 시작할 때). 그래서 이름표만 다른 같은 소리는 지문이 같다(ADR-0014 인코더 표시). 48kHz가 아니어서 48kHz로 맞춘 곡은 맞춘 뒤의 소리로 셈한다(ADR-0014 샘플링 레이트 통일, `MP3_VERSION` 3) |
| | `created_at`, `updated_at` | `TIMESTAMP(6)` | 아님 | UTC. `updated_at`은 트리거 |
| | `deleted_at` | `TIMESTAMP(6)` | 널 | 지운 때. 7일 뒤 완전히 지운다 |
| `playlist` | `playlist_id` | `NUMBER(10)` | 아님 | PK. 시퀀스 |
| | `name` | `VARCHAR2(200 CHAR)` | 아님 | 이름 규칙, 유일 |
| | `created_at` | `TIMESTAMP(6)` | 아님 | UTC |
| `playlist_track` | `playlist_id`, `track_id` | `NUMBER(10)` | 아님 | PK(둘), 둘 다 FK(곡 쪽 인덱스) |
| | `position` | `NUMBER(10)` | 아님 | >= 1. (`playlist_id`, `position`) 유일, 커밋 때 검사(DEFERRABLE) |
| `lyrics_edit` | `edit_id` | `NUMBER(10)` | 아님 | PK. 자동 번호 |
| | `track_id` | `NUMBER(10)` | 아님 | FK `track`(ON DELETE CASCADE), 인덱스 |
| | `line_no` | `NUMBER(10)` | 아님 | >= 1 |
| | `before`, `after` | `VARCHAR2(4000)` | 아님 | 바꾸기 전과 뒤 |
| | `applied` | `NUMBER(1)` | 아님 | 0, 1 |
| | `verdict` | `VARCHAR2(10)` | 널 | `맞음`, `틀림`, `모름`, `규칙` |
| | `change_set_id` | `NUMBER(10)` | 널 | FK `change_set`(ON DELETE CASCADE), 인덱스. 널이면 지금 기록 |
| `lyrics_keep` | `word` | `VARCHAR2(200 CHAR)` | 아님 | PK, 이름 규칙 |
| `artist_alias` | `alias_key` | `VARCHAR2(1000 CHAR)` | 아님 | PK. `= LOWER(값)`. 앱이 `ingest.key`(공백, 금지 문자, 대소문자, 자모 분리 차이를 없앰)에 파이썬 `str.lower`를 더해 만든다 |
| | `alias`, `artist` | `VARCHAR2(1000 CHAR)` | 아님 | 이름 규칙(`track.artist`와 같음) |
| | `created_at` | `TIMESTAMP(6)` | 아님 | UTC |
| `artist_alias_change` | `change_set_id` | `NUMBER(10)` | 아님 | PK(둘)의 앞, FK `change_set`(ON DELETE CASCADE) |
| | `alias_key` | `VARCHAR2(1000 CHAR)` | 아님 | PK(둘)의 뒤, FK `artist_alias`(ON DELETE CASCADE), 인덱스 |
| | `artist` | `VARCHAR2(1000 CHAR)` | 아님 | 바뀌기 전 쓸 이름. 이름 규칙 |
| `change_set` | `change_set_id` | `NUMBER(10)` | 아님 | PK. 시퀀스 `change_set_seq`. 앱이 커밋 전에 받아 진행 기록에 적는다 |
| | `kind` | `VARCHAR2(10)` | 아님 | `수정`, `삭제` |
| | `changed_at`, `undone_at` | `TIMESTAMP(6)` | 앞은 아님 | `undone_at >= changed_at` |
| `track_change` | `change_set_id`, `track_id` | `NUMBER(10)` | 아님 | PK(둘), 둘 다 FK(ON DELETE CASCADE), 곡 쪽 인덱스 |
| | `title`, `artist`, `album_id`, `duration_ms`, `source`, `lyrics_raw`, `lyrics`, `lyrics_made`, `verified_at`, `mp3_key`, `mp3_bytes`, `mp3_ms`, `mp3_tags`, `sound_sha256` | `track`과 같음 | `track`과 같음 | 바뀌기 전 값. `album_id`는 FK. 되돌리면 이 값과 옛 mp3로 돌아가므로 mp3를 다시 만들지 않는다 |
| | `mp3_key`, `mp3_bytes`, `mp3_tags` | `track`과 같음 | 아님 | 바뀌기 전 완성 mp3. 되돌리면 이 파일로 돌아간다 |

### 오라클에서 틀리기 쉬운 것

- **빈 글자열은 NULL이다.** 오라클은 길이 0인 글자를 널로 다룬다(SQL Language Reference, Nulls). 그래서 연주곡의 가사는 빈 글이 아니라 널이다. 규칙: `lyrics`가 널이면 `lyrics_raw`가 널이거나 공백·탭·줄바꿈만 있다. `lyrics`가 널이 아니면 길이가 0보다 크다. 확인함.
- **SQLite 문법이 없다.** `GLOB` 대신 `REGEXP_LIKE`와 `UNISTR`, `strftime` 대신 `SYS_EXTRACT_UTC(SYSTIMESTAMP)`, `STRICT` 대신 컬럼 타입을 쓴다. 이름 규칙(빈 값, 앞뒤 공백, 제어 문자, 숨은 공백 U+00A0·U+200B~200F·U+2028·U+2029·U+FEFF, 한글 자모 U+1100~11FF)과 가사 규칙(줄 끝 공백, 탭, CR, 두 칸 공백, 빈 줄 셋, 앞뒤 줄바꿈)은 D1의 시험 사례를 그대로 돌려 같은 까닭으로 막히는지 본다.
- **NFC는 DB가 본다.** 이름 칸은 CHECK `값 = COMPOSE(값)`. 확인함: 오라클 `COMPOSE`는 할당된 코드 포인트 159,865개 모두에서 파이썬 NFC와 같았다. CLOB에는 `COMPOSE` 비교를 CHECK에 쓸 수 없어(ORA-22848) 트리거로 막는다. 확인함.
- **CLOB과 CHECK.** `INSTR`, `REGEXP_LIKE`, `LENGTH`는 CLOB에도 CHECK에서 된다. `DBMS_LOB` 함수는 CHECK에 못 쓴다(ORA-00904). 확인함.
- **대소문자 무시.** 열쇠는 앱이 파이썬 `str.lower`로 만든다. DB는 열쇠에 대문자가 없는지(`= LOWER(값)`)만 본다. 확인함: 파이썬이 만든 소문자를 오라클 `LOWER`가 다시 바꾸는 글자는 없다(맞는 열쇠를 막지 않는다). 다만 파이썬은 바꾸고 오라클은 그대로 두는 글자가 1,102개 있어, DB가 이름에서 열쇠를 다시 만들 수는 없다. 그래서 열쇠는 앱의 몫으로 적고 시험한다.
- **유일은 지우지 않은 곡에만.** 함수 기반 유일 인덱스 `(CASE WHEN deleted_at IS NULL THEN artist_key END, CASE WHEN deleted_at IS NULL THEN title_key END)`. 모두 널인 행은 인덱스에 들어가지 않는다. 확인함.
- **자동 번호.** 곡과 앨범은 `GENERATED BY DEFAULT AS IDENTITY`다. 옮기거나 되살릴 때는 번호를 그대로 넣고, 끝나면 `START WITH LIMIT VALUE`로 다음 번호가 겹치지 않게 한다. 번호는 나중에 바꾸지 않는다(트리거). 빈틈없는 번호 규칙(트리거, 뷰, 표 잠금)은 ADR-0014에서 없앴다.
- **순서 바꾸기.** (`playlist_id`, `position`)의 유일은 `DEFERRABLE INITIALLY DEFERRED`라 맞바꿀 때 중간에 겹쳐도 되고, 커밋 때 겹치면 막는다. 확인함.
- **예약어.** `RAW`는 예약어라 컬럼 이름으로 못 쓴다(ORA-03050). 확인함.
- **글자 길이.** 컨테이너는 `MAX_STRING_SIZE = STANDARD`(VARCHAR2 4,000바이트)였다. `VARCHAR2(1000 CHAR)`는 AL32UTF8에서 4,000바이트 안이다. Autonomous DB의 값은 확인 필요(만든 뒤 읽는다). 가사는 4,000바이트를 넘을 수 있어 CLOB이다.
- **외래 키에 인덱스.** 모든 FK 컬럼에 인덱스를 둔다.
- **목록은 CLOB·BLOB을 읽지 않는다.** 목록 조회는 표기, 길이, 번호, 지문만 고른다. 가사와 그림은 곡 하나나 앨범 하나를 열 때 따로 받는다.

### 도장과 때

- 표기(곡명, 가수, 앨범, 길이, 출처)가 바뀌면 `verified_at`을 비운다. 어느 길로 고쳐도 빠지지 않게 행 트리거(BEFORE UPDATE)가 한다. 같은 문장이 `verified_at`도 다른 값으로 적으면 그 값을 둔다. 되돌리기가 옛 표기와 옛 도장을 함께 돌려놓는 길이다.
- `updated_at`은 행 트리거가 적는다. 때는 모두 UTC다.

### 계정과 마이그레이션

- 마이그레이션은 `db/migrations/NNNN_이름.sql`이다. 적용한 것은 `schema_migration`(번호, 파일 sha256, 적용한 때)에 남긴다. 적용한 파일이 바뀌면 멈춘다.
- 표 주인 `PTAH_OWNER`만 DDL을 한다. 앱 `PTAH_APP`은 필요한 표의 읽기·쓰기(SELECT, INSERT, UPDATE, DELETE)와 시퀀스 사용만 갖는다. `schema_migration`은 읽기만 한다. ADMIN은 두 계정을 만들 때 처음 한 번만 쓴다.
- 앱 사용자는 주인 스키마의 크기를 볼 수 없다. 그래서 주인의 권한으로 도는 함수 `ptah_bytes()`(0002)가 주인의 표와 색인 크기를 재고, 앱에는 그 함수의 실행 권한만 준다. 18GB 경고에 쓴다. 이 때문에 주인은 `CREATE PROCEDURE` 권한도 갖는다.

## 4. 백업의 모양(허깅페이스)

DB 제품과 상관없는 형식이다.

- `tables/<때>/<표>.jsonl`: 표마다 한 줄에 한 행. 때는 ISO 8601(UTC), BLOB은 넣지 않는다(앨범아트는 파일로).
- `files/<sha256>`: 앨범아트와 완성 mp3. 이름은 내용의 sha256이다. 곡명을 쓰지 않는다. 내용이 같으면 한 번만 올린다.
- `manifests/<때>.json`: 그때의 표 파일과 지문, 가리키는 파일 목록과 지문. 맨 마지막에 올린다. 최근 30개를 둔다.
- 어느 manifest도 가리키지 않는 파일만 지운다.
- 새 표가 생기기 전의 백업에는 그 표의 파일이 없다. 복원은 그 표를 0줄로 보고 되살린다(`artist_alias`, `artist_alias_change`는 0003부터). 원래 있던 표가 빠진 백업은 깨진 것으로 보고 멈춘다.
- 복원(`just ptah restore`)은 빈 DB에만 된다. 곡이 있는 DB는 거부한다.
