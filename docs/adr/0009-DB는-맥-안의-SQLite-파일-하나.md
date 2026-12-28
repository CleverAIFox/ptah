---
status: superseded by ADR-0011
date: 2026-12-28
decision-makers: CleverAIFox
---

# DB는 맥 안의 SQLite 파일 하나

ADR-0001의 DB 부분(PostgreSQL을 OrbStack의 Compose로 띄움, 127.0.0.1:5433, 진짜 DB와 시험 DB, `just secret`의 계정)과 ADR-0005의 백업·복구 방법(pg_dump, 컨테이너, 키체인 계정)을 대신한다. ADR-0005의 원칙은 그대로다. DB를 바꾼 명령이 끝나면 SSD에 지문이 붙은 백업을 남기고, DB가 없으면 SSD의 가장 새 백업에서 되살리며, 깨진 백업이나 SSD 없이 빈 DB로 조용히 시작하지 않는다. 받아들여진 두 ADR의 본문은 고치지 않는다. 이 ADR이 받아들여지면 두 ADR의 상태를 `superseded by ADR-0009`(0001은 DB 부분만)로 바꾸는 일은 사용자가 정한다.

## 맥락과 문제

Ptah는 한 사람이 맥북 한 대에서, 필요할 때만 켜는 앱이 된다(ADR-0010). PostgreSQL을 쓰면 앱을 켜기 전에 OrbStack과 컨테이너가 떠 있어야 하고, 계정 두 개를 키체인에 둬야 하며, 포맷 뒤에도 그것을 다시 정해야 한다. 켜 둘 것이 없어야 앱 아이콘 하나로 시작할 수 있다. 이번 결정의 이유는 값의 품질이 아니다. PostgreSQL이 지키던 검사는 하나도 줄이지 않는다(사용자 지시, 2026-12-27).

## 결정 동인

- 켜 둘 서버, 컨테이너, 계정이 없다.
- PostgreSQL이 막던 잘못된 값을 똑같이 막는다. 막는 곳이 SQLite인지 앱 코드인지 시험으로 보인다.
- SSD가 없어도 보관함, 찾기, 가사, 앨범아트는 보인다.
- 앱과 명령줄이 같은 곡을 한꺼번에 바꾸지 못한다. 프로세스가 죽으면 차례가 풀린다.

## 고려한 선택지

- PostgreSQL을 그대로 둔다
- SQLite 파일 하나(맥 안 `~/Library/Application Support/Ptah/`)
- SQLite를 쓰고 바뀐 것을 PostgreSQL에 비동기로 옮겨 둔다
- SQLite 파일을 SSD에 둔다

## 결정

선택: "SQLite 파일 하나". 이유: 켜 둘 것이 없고, 한 사람이 한 기기에서 쓰는 앱의 파일로 SQLite가 맞는 자리다. SQLite는 스스로를 클라이언트·서버 DB가 아니라 fopen()과 견주고, 데스크톱 앱의 파일 형식으로 쓰라고 한다. 클라이언트·서버 DB가 나은 곳으로는 네트워크 너머의 여러 클라이언트, 높은 동시 쓰기, 아주 큰 데이터를 든다. Ptah는 셋 다 아니다(sqlite.org, 아래).

- DB에 들어가는 문은 `db.connect()` 하나다. 연결마다 외래 키 검사를 켜고, 표의 CHECK가 부르는 결정적 함수 `nfc`, `ptah_lower`, `sha256`을 등록한다. 이 문을 거치지 않은 도구는 "unknown function"으로 쓰기에 실패한다.
- 표는 STRICT다. 빈 값, 앞뒤 공백, 숨은 공백, NFD, 가수+곡명 중복(대소문자, 한글), 길이 범위, 출처 값, JPEG·PNG 그림, 이름이 바뀌면 지워지는 확인 도장, 가장 작은 빈 번호부터 쓰기를 CHECK, 유일 색인, 트리거, 뷰로 막는다. PostgreSQL의 보장 하나하나를 `tests/integration/test_schema.py`가 시험한다(PR #38에 표).
- 앨범과 곡은 따로 두고, 앨범아트는 앨범 표에 한 번만 원본 바이트로 둔다.
- 곡을 바꾸는 차례는 DB 옆 `<db>.turn` 파일의 `flock`이다. 프로세스가 죽으면 운영체제가 푼다.
- 백업은 SQLite의 온라인 백업으로 뜨고, 뜬 파일을 열어 `integrity_check`와 `foreign_key_check`를 본 뒤에 지문을 붙인 이름을 준다. 최근 10개를 둔다.
- DB 파일이 없으면 SSD의 가장 새 백업에서 되살린다. SSD가 없으면 아무것도 만들지 않고 멈춘다.

옛것은 어떻게?: 소급 기준 3(기계가 정확히 바꿀 수 있는 것). PostgreSQL의 100곡, 95앨범, 교정 기록 53줄을 SSD `ptah/임시/`의 일회용 스크립트로 옮기고 모든 표의 행 수와 모든 칸(그림은 해시)을 대조했다. 다른 칸이 없어 바꿨다(2026-12-27). PostgreSQL 볼륨과 마지막 pg_dump 백업은 지우지 않고 남겼다. 지우는 일은 사용자가 정한다.

### 결과

- 좋은 점: OrbStack, 컨테이너, DB 계정 없이 앱 아이콘 하나로 켠다. 포맷 뒤 할 일은 SSD를 꽂고 앱을 켜는 것이다. SSD를 빼도 보관함을 본다.
- 나쁜 점: 검사의 일부가 앱 코드의 함수에 기댄다. 다른 도구로 DB를 열면 읽기는 되지만 쓰기는 막힌다. 손으로 고칠 때도 `ptah` 명령을 거쳐야 한다.
- 나쁜 점: 동시에 쓰는 사람은 한 명이다. 여러 기기나 여러 사람이 쓰게 되면 다시 정한다.

### 확인 방법

- `tests/integration/test_schema.py`: PostgreSQL이 지키던 보장마다 시험이 있다.
- `tests/integration/test_db.py`: 새 맥에서 SSD 백업으로 되살리기, 깨진 백업, 쓰는 중의 백업, 프로세스가 죽으면 풀리는 차례.
- CI의 `integration`이 PR마다 지어낸 20곡을 넣고, DB 폴더를 지우고, 되살려 내용의 해시가 같은지 본다(`recover.sh`).

## 선택지별 장단점

### PostgreSQL을 그대로 둔다

- 좋은 점: 이미 돌고 있고, 검사가 DB 안에만 있다.
- 나쁜 점: 앱을 켜기 전에 컨테이너가 떠 있어야 한다. 한 사람이 가끔 쓰는 앱에 서버 하나를 늘 켜 두거나, 켤 때마다 기다린다.

### SQLite + PostgreSQL로 비동기 복사

- 좋은 점: PostgreSQL에도 사본이 있다.
- 나쁜 점: 그 사본을 읽는 사람이 없다. 켜 둘 것이 다시 생기고, 두 DB가 어긋났을 때 어느 쪽이 맞는지 정할 일이 늘어난다. 백업은 SSD의 지문 붙은 SQLite 파일이 이미 맡는다.

### SQLite 파일을 SSD에 둔다

- 좋은 점: DB와 백업이 한곳에 있다.
- 나쁜 점: SSD를 빼면 쓰던 DB가 깨질 수 있다. exFAT의 잠금을 믿기 어렵다. SSD 없이 보관함을 볼 수 없다.

## 추가 정보

- SQLite, "Appropriate Uses For SQLite", https://www.sqlite.org/whentouse.html (2026-12-28에 읽음). "SQLite does not compete with client/server databases. SQLite competes with fopen()." 「Application file format」에서 데스크톱 앱의 파일 형식으로 쓰는 예를, 「Situations Where A Client/Server RDBMS May Work Better」에서 네트워크 너머의 여러 클라이언트, 높은 동시 쓰기, 아주 큰 데이터를 든다. 네트워크 파일 시스템의 잠금은 믿기 어렵다고 적는다(SSD에 두지 않는 이유와 같다).
- Kleppmann, Wiggins, van Hardenberg, McGranaghan, "Local-first software: you own your data, in spite of the cloud", Onward! 2019, doi:10.1145/3359591.3359737 (2026-12-28에 PDF로 읽음). 2장은 데이터의 주 사본을 자기 기기에 두고 네트워크 없이도 읽고 쓰는 것을 이상으로 든다("The Network Is Optional"). 이 결정의 "맥 안의 파일이 원본, SSD는 백업"과 같은 방향이다. 다만 논문의 중심은 여러 기기·여러 사람의 동기화(CRDT)이고, 혼자 쓰는 앱이면 보통의 자료 구조로 충분하다고 적는다. 그래서 CRDT나 동기화는 이 결정에 넣지 않았다.
- 옮긴 결과와 보장 표: PR #38
- 근거 노트: 노트 없음. 두 자료의 vault 노트는 vault 이슈로 요청한다(AGENTS.md 「사실과 출처」).

## 면접 한 문장

한 사람이 맥 한 대에서 필요할 때만 켜는 앱이라 DB 서버를 걷어 내고 SQLite 파일 하나로 바꿨고, PostgreSQL이 막던 잘못된 값은 STRICT 표와 하나뿐인 DB 문, 보장마다의 시험으로 그대로 막는다.
