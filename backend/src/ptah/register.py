"""짝지은 곡을 DB에 넣고 확인 도장을 찍는다."""

import psycopg

from .inbox import Song
from .lyrics import normalize

_FIND_ALBUM = """
SELECT album_id FROM album WHERE title = %(title)s AND art_sha256 = sha256(%(art)s)
"""

_ADD_ALBUM = """
INSERT INTO album (title, art) VALUES (%(title)s, %(art)s) RETURNING album_id
"""

_FIND_TRACK = """
SELECT track_id FROM track
WHERE lower(artist) = lower(%(artist)s) AND lower(title) = lower(%(title)s)
"""

_ADD_TRACK = """
INSERT INTO track
  (album_id, title, artist, duration_ms, source, lyrics_raw, lyrics)
VALUES
  (%(album_id)s, %(title)s, %(artist)s, %(duration_ms)s, %(source)s,
   %(raw)s, %(lyrics)s)
"""

# 값이 하나도 바뀌지 않으면 건너뛴다
_CHANGE_TRACK = """
UPDATE track SET
  album_id = %(album_id)s, title = %(title)s, artist = %(artist)s,
  duration_ms = %(duration_ms)s, source = %(source)s, lyrics_raw = %(raw)s,
  lyrics = CASE WHEN lyrics_raw = %(raw)s THEN lyrics ELSE %(lyrics)s END,
  lyrics_made = CASE WHEN lyrics_raw = %(raw)s THEN lyrics_made END
WHERE track_id = %(track_id)s
  AND (album_id, title, artist, duration_ms, source, lyrics_raw) IS DISTINCT FROM
      (%(album_id)s, %(title)s, %(artist)s, %(duration_ms)s, %(source)s, %(raw)s)
"""

_ORPHANS = """
DELETE FROM album a
WHERE NOT EXISTS (SELECT 1 FROM track t WHERE t.album_id = a.album_id)
"""


def save(conn: psycopg.Connection, song: Song) -> str:
    """한 곡을 넣고 새로 넣음, 고침, 그대로 중 하나를 돌려준다.

    먼저 찾아보고 없을 때만 넣는다. ON CONFLICT로 넣으면 겹칠 때마다 번호가
    하나씩 버려진다. 쓰는 사람이 하나라 동시에 넣는 일은 없다.
    """
    e = song.entry
    raw = song.lyrics_raw.replace("\x00", "")
    names = {"title": e.title, "artist": e.artist}
    picture = {"title": e.album, "art": song.art}
    with conn.transaction():
        album = (
            conn.execute(_FIND_ALBUM, picture).fetchone()
            or conn.execute(_ADD_ALBUM, picture).fetchone()
        )
        assert album is not None
        values = {
            **names,
            "album_id": album[0],
            "duration_ms": e.duration_ms,
            "source": e.source,
            "raw": raw,
            "lyrics": normalize(raw),
        }
        old = conn.execute(_FIND_TRACK, names).fetchone()
        if old is None:
            conn.execute(_ADD_TRACK, values)
            return "새로 넣음"
        done = conn.execute(_CHANGE_TRACK, {**values, "track_id": old[0]})
        conn.execute(_ORPHANS)
    return "고침" if done.rowcount else "그대로"


def unverified(conn: psycopg.Connection) -> list[tuple[int, str]]:
    """아직 정답과 견주지 않은 곡의 번호와 `노래.txt` 모양의 한 줄."""
    rows = conn.execute(
        "SELECT track_id, t.title, artist, a.title, duration_ms / 1000, source"
        " FROM track t JOIN album a USING (album_id)"
        " WHERE verified_at IS NULL ORDER BY track_id"
    ).fetchall()
    return [
        (n, f"{t}/{who}//{album}///{s // 60}:{s % 60:02}////{source}")
        for n, t, who, album, s, source in rows
    ]


def verify(conn: psycopg.Connection, track_ids: list[int]) -> list[int]:
    """확인 도장을 찍는다. 없는 번호가 하나라도 있으면 아무것도 찍지 않는다."""
    rows = conn.execute(
        "SELECT track_id FROM track WHERE track_id = ANY(%s)", (track_ids,)
    ).fetchall()
    if missing := sorted(set(track_ids) - {n for (n,) in rows}):
        return missing
    conn.execute(
        "UPDATE track SET verified_at = now()"
        " WHERE track_id = ANY(%s) AND verified_at IS NULL",
        (track_ids,),
    )
    return []
