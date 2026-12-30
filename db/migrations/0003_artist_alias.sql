-- 가수의 다른 이름(ADR-0015, docs/db/model.md). 표 주인(PTAH_OWNER)으로 돈다.
-- 이름 규칙과 열쇠 규칙은 track과 같다. 앱에는 읽기·쓰기만 준다(db.grant).

-- 들어온 가수 이름 하나와 쓸 이름. 한 사람(또는 한 팀)의 이름이다. `가, 나` 같은 묶음은 넣지 않는다
CREATE TABLE artist_alias (
  -- 비교용 이름. 앱이 ingest.key에 파이썬 str.lower를 더해 만든다. DB는 대문자가 없는지만 본다
  alias_key  VARCHAR2(1000 CHAR) NOT NULL CONSTRAINT artist_alias_pk PRIMARY KEY
               CONSTRAINT artist_alias_key CHECK (alias_key = LOWER(alias_key)),
  alias      VARCHAR2(1000 CHAR) NOT NULL CONSTRAINT artist_alias_alias_clean CHECK (  -- 들어온 표기
               alias = TRIM(alias) AND alias = COMPOSE(alias)
               AND NOT REGEXP_LIKE(alias, '[' || UNISTR('\0001') || '-' || UNISTR('\001F')
                 || UNISTR('\007F\00A0\200B') || '-' || UNISTR('\200F\2028\2029\FEFF')
                 || UNISTR('\1100') || '-' || UNISTR('\11FF') || ']')),
  artist     VARCHAR2(1000 CHAR) NOT NULL CONSTRAINT artist_alias_artist_clean CHECK (  -- 쓸 이름
               artist = TRIM(artist) AND artist = COMPOSE(artist)
               AND NOT REGEXP_LIKE(artist, '[' || UNISTR('\0001') || '-' || UNISTR('\001F')
                 || UNISTR('\007F\00A0\200B') || '-' || UNISTR('\200F\2028\2029\FEFF')
                 || UNISTR('\1100') || '-' || UNISTR('\11FF') || ']')),
  created_at TIMESTAMP(6) DEFAULT SYS_EXTRACT_UTC(SYSTIMESTAMP) NOT NULL
)
/

-- 어느 수정이 바꾼 쓸 이름의 옛 값. 되돌리면 이 값으로 돌아간다
CREATE TABLE artist_alias_change (
  change_set_id NUMBER(10) NOT NULL
                  CONSTRAINT artist_alias_change_set_fk REFERENCES change_set ON DELETE CASCADE,
  alias_key     VARCHAR2(1000 CHAR) NOT NULL
                  CONSTRAINT artist_alias_change_alias_fk REFERENCES artist_alias ON DELETE CASCADE,
  artist        VARCHAR2(1000 CHAR) NOT NULL CONSTRAINT artist_alias_change_clean CHECK (  -- 바뀌기 전
                  artist = TRIM(artist) AND artist = COMPOSE(artist)
                  AND NOT REGEXP_LIKE(artist, '[' || UNISTR('\0001') || '-' || UNISTR('\001F')
                    || UNISTR('\007F\00A0\200B') || '-' || UNISTR('\200F\2028\2029\FEFF')
                    || UNISTR('\1100') || '-' || UNISTR('\11FF') || ']')),
  CONSTRAINT artist_alias_change_pk PRIMARY KEY (change_set_id, alias_key)
)
/
CREATE INDEX artist_alias_change_alias ON artist_alias_change (alias_key)
/
