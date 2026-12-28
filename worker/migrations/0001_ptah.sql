-- Ptah 표(D1). 원본은 여기와 R2에 있다(ADR-0011).
-- DB는 값을 고치지 않고 잘못된 값을 거부만 한다. 쓰는 문은 Worker 하나다(src/check.ts).
-- D1에는 파이썬이 등록하던 함수(nfc, ptah_lower, sha256)가 없다.
--   NFC 전체 검사와 소문자 열쇠는 Worker가 한다. 표는 그 밖의 모든 것을 스스로 막는다.
--   한글 자모 분리(NFD, U+1100~U+11FF)는 표도 막는다. 맥 파일 이름에서 가장 흔히 들어온다.

-- 이름 칸: 빈 값, 앞뒤 공백, 제어 문자와 숨은 공백, 한글 자모 분리 거부
-- 숨은 공백: U+00A0, U+200B~U+200F, U+2028, U+2029, U+FEFF

-- R2에 있는 파일. 이름은 내용의 sha256(소문자 16진수 64자)
CREATE TABLE file (
  file_key     TEXT PRIMARY KEY CONSTRAINT file_key_is_sha256 CHECK (
                 length(file_key) = 64 AND file_key NOT GLOB '*[^0-9a-f]*'),
  size         INTEGER NOT NULL CONSTRAINT file_size CHECK (size > 0),
  mime         TEXT NOT NULL CONSTRAINT file_mime CHECK (
                 mime IN ('image/jpeg', 'image/png', 'audio/mpeg')),
  created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
  unused_since TEXT CONSTRAINT file_unused_since CHECK (
                 unused_since IS NULL OR datetime(unused_since) IS NOT NULL)
                                            -- 아무 곡도 가리키지 않게 된 때. 7일 뒤 지운다
) STRICT;

CREATE TABLE album (
  album_id INTEGER PRIMARY KEY,             -- 비어 있는 가장 작은 번호(album_number)
  title    TEXT NOT NULL CONSTRAINT album_title_clean CHECK (
             title <> '' AND title = trim(title)
             AND title NOT GLOB ('*[' || char(1) || '-' || char(31) || char(127, 160, 8203)
               || '-' || char(8207, 8232, 8233, 65279) || ']*')
             AND title NOT GLOB ('*[' || char(4352) || '-' || char(4607) || ']*')),
  art_key  TEXT NOT NULL REFERENCES file ON DELETE RESTRICT,
  CONSTRAINT album_identity UNIQUE (title, art_key)
) STRICT;

CREATE TABLE track (
  track_id      INTEGER PRIMARY KEY,        -- 뜻 없는 번호. 비어 있는 가장 작은 번호(track_number)
  album_id      INTEGER NOT NULL REFERENCES album ON DELETE RESTRICT,
  title         TEXT NOT NULL CONSTRAINT track_title_clean CHECK (
                  title <> '' AND title = trim(title)
                  AND title NOT GLOB ('*[' || char(1) || '-' || char(31) || char(127, 160, 8203)
                    || '-' || char(8207, 8232, 8233, 65279) || ']*')
                  AND title NOT GLOB ('*[' || char(4352) || '-' || char(4607) || ']*')),
  artist        TEXT NOT NULL CONSTRAINT track_artist_clean CHECK (  -- 여러 명이어도 출처 표기 그대로
                  artist <> '' AND artist = trim(artist)
                  AND artist NOT GLOB ('*[' || char(1) || '-' || char(31) || char(127, 160, 8203)
                    || '-' || char(8207, 8232, 8233, 65279) || ']*')
                  AND artist NOT GLOB ('*[' || char(4352) || '-' || char(4607) || ']*')),
  title_key     TEXT NOT NULL CONSTRAINT track_title_key CHECK (title_key = lower(title_key) AND title_key <> ''),
  artist_key    TEXT NOT NULL CONSTRAINT track_artist_key CHECK (artist_key = lower(artist_key) AND artist_key <> ''),
                                            -- 대소문자를 무시한 이름. Worker가 이름에서 만든다(파이썬 str.lower와 같음)
  duration_ms   INTEGER NOT NULL CONSTRAINT track_duration CHECK (duration_ms BETWEEN 30000 AND 1800000),
  source        TEXT NOT NULL CONSTRAINT track_source CHECK (source IN ('애플', '벅스')),  -- 네 칸을 베껴 온 곳
  lyrics_raw    TEXT NOT NULL,              -- 붙여 넣은 원본. 규칙이 바뀌면 여기서 다시 만든다. 빈 글이면 연주곡
  lyrics        TEXT NOT NULL,              -- mp3에 들어갈 가사
  lyrics_made   TEXT,                       -- 무엇으로 다듬었나(규칙 판, 교정 판, 모델). 비어 있으면 아직
  verified_at   TEXT CONSTRAINT track_verified_at CHECK (verified_at IS NULL OR datetime(verified_at) IS NOT NULL),
                                            -- 정답과 견줘 확인한 때(UTC). 비어 있으면 가사와 mp3로 넘어가지 않는다
  mp3_key       TEXT NOT NULL REFERENCES file ON DELETE RESTRICT,   -- 지금의 mp3(넣은 것, 완성하면 완성본)
  mp3_ms        INTEGER NOT NULL,           -- mp3를 읽어 잰 길이
  mp3_done      INTEGER NOT NULL DEFAULT 0 CONSTRAINT track_mp3_done CHECK (mp3_done IN (0, 1)),
                                            -- 1이면 mp3_key가 검사를 통과한 완성본
  mp3_tags      TEXT CONSTRAINT track_mp3_tags CHECK (
                  mp3_tags IS NULL OR (length(mp3_tags) = 64 AND mp3_tags NOT GLOB '*[^0-9a-f]*')),
                                            -- 완성본에 쓴 태그 값의 지문. 같으면 다시 쓰지 않는다
  sound_sha256  TEXT NOT NULL CONSTRAINT track_sound CHECK (
                  length(sound_sha256) = 64 AND sound_sha256 NOT GLOB '*[^0-9a-f]*'),
                                            -- 넣은 mp3의 소리 부분(태그 뺀) 지문. 완성본도 같아야 한다
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
  updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
  -- 적은 길이와 mp3 길이는 1초 미만으로만 달라도 된다(딱 1초도 안 된다)
  CONSTRAINT length_matches_mp3 CHECK (abs(duration_ms - mp3_ms) < 1000),
  CONSTRAINT done_has_tags CHECK (mp3_done = 0 OR mp3_tags IS NOT NULL),
  CONSTRAINT lyrics_is_clean CHECK (
    lyrics NOT GLOB ('*[' || char(13, 9, 160, 8203) || '-' || char(8207, 65279) || ']*')
    AND lyrics NOT GLOB ('*[' || char(4352) || '-' || char(4607) || ']*')
    AND instr(lyrics, char(10) || ' ') = 0 AND instr(lyrics, ' ' || char(10)) = 0
    AND lyrics NOT GLOB ' *' AND lyrics NOT GLOB '* '
    AND instr(lyrics, '  ') = 0
    AND instr(lyrics, char(10, 10, 10)) = 0
    AND lyrics NOT GLOB (char(10) || '*') AND lyrics NOT GLOB ('*' || char(10))
  ),
  CONSTRAINT instrumental_has_no_lyrics CHECK (
    lyrics <> '' OR trim(lyrics_raw, ' ' || char(13, 10, 9)) = ''
  )
) STRICT;

-- 파일 이름이 <아티스트>-<곡명>.mp3이고 윈도우는 대소문자를 구분하지 않는다
CREATE UNIQUE INDEX track_file_identity ON track (artist_key, title_key);
CREATE INDEX track_album_id ON track (album_id);
CREATE INDEX track_mp3_key ON track (mp3_key);
CREATE INDEX album_art_key ON album (art_key);

-- 맞춤법으로 바뀐 곳. 되짚어 보고 되돌리는 데 쓴다
CREATE TABLE lyrics_edit (
  edit_id  INTEGER PRIMARY KEY,
  track_id INTEGER NOT NULL REFERENCES track ON DELETE CASCADE,
  line_no  INTEGER NOT NULL CONSTRAINT lyrics_edit_line CHECK (line_no >= 1),
  before   TEXT NOT NULL,
  after    TEXT NOT NULL,
  applied  INTEGER NOT NULL CONSTRAINT lyrics_edit_applied CHECK (applied IN (0, 1)),
                                            -- 0이면 코드가 막았거나 판정자가 되돌린 것
  verdict  TEXT CONSTRAINT lyrics_edit_verdict CHECK (verdict IN ('맞음', '틀림', '모름', '규칙'))
                                            -- 비어 있으면 아직 판정 전. 규칙은 분명히 틀린 표기(sound._KNOWN)
) STRICT;
CREATE INDEX lyrics_edit_track_id ON lyrics_edit (track_id);

-- 앞으로 고치지 말 말
CREATE TABLE lyrics_keep (
  word TEXT PRIMARY KEY CONSTRAINT lyrics_keep_clean CHECK (
    word <> '' AND word = trim(word)
    AND word NOT GLOB ('*[' || char(1) || '-' || char(31) || char(127, 160, 8203)
      || '-' || char(8207, 8232, 8233, 65279) || ']*')
    AND word NOT GLOB ('*[' || char(4352) || '-' || char(4607) || ']*'))
) STRICT;

-- 표기를 고치면 확인 도장을 지운다. 어느 길로 고쳐도 빠지지 않게 DB가 한다
CREATE TRIGGER track_clear_verified AFTER UPDATE ON track
  WHEN (OLD.title, OLD.artist, OLD.album_id, OLD.duration_ms, OLD.source)
    IS NOT (NEW.title, NEW.artist, NEW.album_id, NEW.duration_ms, NEW.source)
BEGIN
  UPDATE track SET verified_at = NULL WHERE track_id = NEW.track_id;
END;

CREATE TRIGGER track_touch AFTER UPDATE ON track
BEGIN
  UPDATE track SET updated_at = strftime('%Y-%m-%d %H:%M:%f', 'now')
  WHERE track_id = NEW.track_id;
END;

-- 번호는 1부터 빈틈없이. 지워진 번호가 있으면 그것부터 다시 쓴다.
-- 넣는 쪽이 이 뷰에서 번호를 받아 적고, 다른 번호면 DB가 거부한다.
CREATE VIEW free_album_id AS
  SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM album WHERE album_id = 1) THEN 1
    ELSE (SELECT min(album_id) + 1 FROM album a
          WHERE NOT EXISTS (SELECT 1 FROM album b WHERE b.album_id = a.album_id + 1)) END AS n;
CREATE VIEW free_track_id AS
  SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM track WHERE track_id = 1) THEN 1
    ELSE (SELECT min(track_id) + 1 FROM track a
          WHERE NOT EXISTS (SELECT 1 FROM track b WHERE b.track_id = a.track_id + 1)) END AS n;

CREATE TRIGGER album_number BEFORE INSERT ON album
  WHEN NEW.album_id IS NOT (SELECT n FROM free_album_id)
BEGIN
  SELECT RAISE(ABORT, 'album_number: 비어 있는 가장 작은 번호(free_album_id)로 넣는다');
END;
CREATE TRIGGER track_number BEFORE INSERT ON track
  WHEN NEW.track_id IS NOT (SELECT n FROM free_track_id)
BEGIN
  SELECT RAISE(ABORT, 'track_number: 비어 있는 가장 작은 번호(free_track_id)로 넣는다');
END;
-- 번호를 나중에 바꾸지도 않는다
CREATE TRIGGER album_number_fixed BEFORE UPDATE OF album_id ON album
  WHEN NEW.album_id IS NOT OLD.album_id
BEGIN
  SELECT RAISE(ABORT, 'album_number: 번호는 바꾸지 않는다');
END;
CREATE TRIGGER track_number_fixed BEFORE UPDATE OF track_id ON track
  WHEN NEW.track_id IS NOT OLD.track_id
BEGIN
  SELECT RAISE(ABORT, 'track_number: 번호는 바꾸지 않는다');
END;
