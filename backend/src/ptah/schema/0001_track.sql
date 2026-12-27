-- Ptah 등록 층 스키마 (PostgreSQL 16 이상)
-- DB는 값을 고치지 않고 잘못된 값을 거부만 한다. 고치는 일은 등록 코드가 한다.


-- 빈 값, 앞뒤 공백, 줄바꿈·탭, 숨은 공백, 자모 분리(NFD) 거부
CREATE DOMAIN clean_name AS text
  CHECK (VALUE <> '')
  CHECK (VALUE = btrim(VALUE))
  CHECK (VALUE !~ '[\x01-\x1f\x7f\u00a0\u200b-\u200f\u2028\u2029\ufeff]')
  CHECK (VALUE IS NFC NORMALIZED);

-- 앨범은 "이름과 그림이 둘 다 같으면 같은 앨범"으로 본다.
-- 이름만 같은 다른 앨범은 그림이 달라 따로 들어간다.
CREATE TABLE album (
  album_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  title      clean_name NOT NULL,
  art        bytea NOT NULL,              -- 받은 바이트 그대로
  art_sha256 bytea GENERATED ALWAYS AS (sha256(art)) STORED,
  art_mime   text GENERATED ALWAYS AS (   -- 확장자가 아니라 내용으로 판정
               CASE WHEN substring(art FROM 1 FOR 3) = '\xffd8ff'::bytea          THEN 'image/jpeg'
                    WHEN substring(art FROM 1 FOR 8) = '\x89504e470d0a1a0a'::bytea THEN 'image/png' END
             ) STORED NOT NULL,
  UNIQUE (title, art_sha256)
);

CREATE TABLE track (
  track_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  album_id     bigint NOT NULL REFERENCES album ON DELETE RESTRICT,
  title        clean_name NOT NULL,
  artist       clean_name NOT NULL,       -- 여러 명이어도 출처 표기 그대로 한 문자열
  duration_ms  integer NOT NULL CHECK (duration_ms BETWEEN 30000 AND 1800000),
  source       text NOT NULL CHECK (source IN ('애플', '벅스')),  -- 네 칸을 베껴 온 곳
  lyrics_raw   text NOT NULL,             -- 붙여 넣은 원본. 규칙이 바뀌면 여기서 다시 만든다. 빈 글이면 연주곡
  lyrics       text NOT NULL,             -- mp3에 들어갈 가사
  lyrics_made  text,                      -- 무엇으로 다듬었나(규칙 판, 교정 판, 모델). 비어 있으면 아직
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT lyrics_is_clean CHECK (
    lyrics !~ '[\r\t\u00a0\u200b-\u200f\ufeff]'
    AND lyrics !~ '(^|\n) | (\n|$)'
    AND lyrics !~ '  '
    AND lyrics !~ '\n\n\n'
    AND lyrics !~ '^\n|\n$'
    AND lyrics IS NFC NORMALIZED
  ),
  CONSTRAINT instrumental_has_no_lyrics CHECK (lyrics <> '' OR btrim(lyrics_raw, E' \r\n\t') = '')
);

-- 파일 이름이 <아티스트>-<곡명>.mp3이고 윈도우는 대소문자를 구분하지 않는다
CREATE UNIQUE INDEX track_file_identity ON track (lower(artist), lower(title));
CREATE INDEX track_album_id ON track (album_id);

-- 맞춤법으로 바뀐 곳. 되짚어 보고 되돌리는 데 쓴다
CREATE TABLE lyrics_edit (
  track_id bigint NOT NULL REFERENCES track ON DELETE CASCADE,
  line_no  integer NOT NULL,
  before   text NOT NULL,
  after    text NOT NULL,
  applied  boolean NOT NULL               -- false면 모델이 고치려 했지만 코드가 막은 것
);
CREATE INDEX lyrics_edit_track_id ON lyrics_edit (track_id);

-- 앞으로 고치지 말 말
CREATE TABLE lyrics_keep (word clean_name PRIMARY KEY);

CREATE FUNCTION touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at := now(); RETURN NEW; END $$;
CREATE TRIGGER track_touch BEFORE UPDATE ON track
  FOR EACH ROW EXECUTE FUNCTION touch_updated_at();


-- 애플 표기 대조 결과. checked는 견줄 때의 네 칸이라, 표기를 고치면 달라져 다시 본다
CREATE TABLE apple_check (
  track_id   bigint PRIMARY KEY REFERENCES track ON DELETE CASCADE,
  checked    text NOT NULL,
  notes      text[] NOT NULL,             -- 비어 있으면 맞음
  seen       boolean NOT NULL DEFAULT false,
  checked_at timestamptz NOT NULL DEFAULT now()
);
