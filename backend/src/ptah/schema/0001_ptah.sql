-- Ptah 표 (SQLite 3.37 이상, STRICT)
-- DB는 값을 고치지 않고 잘못된 값을 거부만 한다. 고치는 일은 등록 코드가 한다.
-- nfc, ptah_lower, sha256은 db.connect가 연결마다 등록하는 함수다.
-- 그 함수가 없는 연결(다른 도구)은 이 표에 쓰지 못한다.

-- 이름 칸: 빈 값, 앞뒤 공백, 제어 문자와 숨은 공백, 자모 분리(NFD) 거부
-- 숨은 공백: U+00A0, U+200B~U+200F, U+2028, U+2029, U+FEFF

CREATE TABLE album (
  album_id   INTEGER PRIMARY KEY,           -- 비어 있는 가장 작은 번호(album_number)
  title      TEXT NOT NULL CONSTRAINT album_title_clean CHECK (
               title <> '' AND title = trim(title)
               AND title NOT GLOB ('*[' || char(1) || '-' || char(31) || char(127, 160, 8203)
                 || '-' || char(8207, 8232, 8233, 65279) || ']*')
               AND nfc(title)),
  art        BLOB NOT NULL,                 -- 받은 바이트 그대로
  art_sha256 BLOB GENERATED ALWAYS AS (sha256(art)) STORED,
  art_mime   TEXT GENERATED ALWAYS AS (   -- 확장자가 아니라 내용으로 판정
               CASE WHEN substr(art, 1, 3) = x'ffd8ff' THEN 'image/jpeg'
                    WHEN substr(art, 1, 8) = x'89504e470d0a1a0a' THEN 'image/png' END
             ) STORED CONSTRAINT album_art_is_picture NOT NULL,
  CONSTRAINT album_identity UNIQUE (title, art_sha256)
) STRICT;

CREATE TABLE track (
  track_id     INTEGER PRIMARY KEY,         -- 뜻 없는 번호. 비어 있는 가장 작은 번호(track_number)
  album_id     INTEGER NOT NULL REFERENCES album ON DELETE RESTRICT,
  title        TEXT NOT NULL CONSTRAINT track_title_clean CHECK (
                 title <> '' AND title = trim(title)
                 AND title NOT GLOB ('*[' || char(1) || '-' || char(31) || char(127, 160, 8203)
                   || '-' || char(8207, 8232, 8233, 65279) || ']*')
                 AND nfc(title)),
  artist       TEXT NOT NULL CONSTRAINT track_artist_clean CHECK (  -- 여러 명이어도 출처 표기 그대로
                 artist <> '' AND artist = trim(artist)
                 AND artist NOT GLOB ('*[' || char(1) || '-' || char(31) || char(127, 160, 8203)
                   || '-' || char(8207, 8232, 8233, 65279) || ']*')
                 AND nfc(artist)),
  duration_ms  INTEGER NOT NULL CONSTRAINT track_duration CHECK (duration_ms BETWEEN 30000 AND 1800000),
  source       TEXT NOT NULL CONSTRAINT track_source CHECK (source IN ('애플', '벅스')),  -- 네 칸을 베껴 온 곳
  lyrics_raw   TEXT NOT NULL,               -- 붙여 넣은 원본. 규칙이 바뀌면 여기서 다시 만든다. 빈 글이면 연주곡
  lyrics       TEXT NOT NULL,               -- mp3에 들어갈 가사
  lyrics_made  TEXT,                        -- 무엇으로 다듬었나(규칙 판, 교정 판, 모델). 비어 있으면 아직
  verified_at  TEXT CONSTRAINT track_verified_at CHECK (verified_at IS NULL OR datetime(verified_at) IS NOT NULL),
                                            -- 정답과 견줘 확인한 때(UTC). 비어 있으면 가사와 mp3로 넘어가지 않는다
  created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
  updated_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
  raw_key      TEXT,                        -- 노래raw/노래의 mp3를 찾는 열쇠(inbox.key). 처음 넣을 때의 <가수>-<곡명>
  done_name    TEXT,                        -- 노래 폴더에 마지막으로 쓴 파일 이름
  CONSTRAINT lyrics_is_clean CHECK (
    lyrics NOT GLOB ('*[' || char(13, 9, 160, 8203) || '-' || char(8207, 65279) || ']*')
    AND instr(lyrics, char(10) || ' ') = 0 AND instr(lyrics, ' ' || char(10)) = 0
    AND lyrics NOT GLOB ' *' AND lyrics NOT GLOB '* '
    AND instr(lyrics, '  ') = 0
    AND instr(lyrics, char(10, 10, 10)) = 0
    AND lyrics NOT GLOB (char(10) || '*') AND lyrics NOT GLOB ('*' || char(10))
    AND nfc(lyrics)
  ),
  CONSTRAINT instrumental_has_no_lyrics CHECK (
    lyrics <> '' OR trim(lyrics_raw, ' ' || char(13, 10, 9)) = ''
  )
) STRICT;

-- 파일 이름이 <아티스트>-<곡명>.mp3이고 윈도우는 대소문자를 구분하지 않는다
CREATE UNIQUE INDEX track_file_identity ON track (ptah_lower(artist), ptah_lower(title));
CREATE INDEX track_album_id ON track (album_id);

-- 맞춤법으로 바뀐 곳. 되짚어 보고 되돌리는 데 쓴다
CREATE TABLE lyrics_edit (
  edit_id  INTEGER PRIMARY KEY,
  track_id INTEGER NOT NULL REFERENCES track ON DELETE CASCADE,
  line_no  INTEGER NOT NULL,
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
    AND nfc(word))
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
-- 쓰기는 한 번에 하나라(BEGIN IMMEDIATE) 두 곳이 같은 번호를 받지 않는다.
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
