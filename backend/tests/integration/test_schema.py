"""표의 규칙 시험: 빈 번호부터 다시 쓰는 번호, 표기를 고치면 지워지는 확인 도장.

곡은 SQL로 바로 넣는다. 등록 명령으로 넣는 시험은 등록 코드와 함께 둔다.
"""

import psycopg
import pytest
from fakes import JPEG, PNG

ALBUM = "INSERT INTO album (title, art) VALUES (%s, %s) RETURNING album_id"
TRACK = (
    "INSERT INTO track (album_id, title, artist, duration_ms, source,"
    " lyrics_raw, lyrics) VALUES (%s, %s, '가', 180000, '애플', '', '')"
    " RETURNING track_id"
)


def put(c, title, art=JPEG):
    (album_id,) = c.execute(ALBUM, (title, art + title.encode())).fetchone()
    (track_id,) = c.execute(TRACK, (album_id, title)).fetchone()
    return track_id


def stamps(c):
    return [
        v is not None
        for (v,) in c.execute("SELECT verified_at FROM track ORDER BY track_id")
    ]


def test_numbers_start_at_one_without_holes(conn):
    assert [put(conn, t) for t in ("하나", "둘", "셋")] == [1, 2, 3]
    albums = conn.execute("SELECT album_id FROM album ORDER BY 1").fetchall()
    assert albums == [(1,), (2,), (3,)]


def test_freed_number_is_used_first(conn):
    for t in ("하나", "둘", "셋"):
        put(conn, t)
    conn.execute("DELETE FROM track WHERE title = '둘'")
    conn.execute("DELETE FROM album WHERE title = '둘'")
    assert put(conn, "넷") == 2
    assert put(conn, "다섯") == 4


def test_lowest_number_comes_first(conn):
    for t in "가나다":
        conn.execute(ALBUM, (t, PNG))
    conn.execute("DELETE FROM album WHERE title IN ('가', '나')")
    ids = [conn.execute(ALBUM, (t, PNG)).fetchone()[0] for t in "라마바"]
    assert ids == [1, 2, 4]


def test_failed_song_leaves_no_hole(conn):
    put(conn, "하나")
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO track (album_id, title, artist, duration_ms, source,"
            " lyrics_raw, lyrics) VALUES (1, '짧음', '가', 1, '애플', '', '')"
        )
    assert put(conn, "둘") == 2


@pytest.mark.parametrize(
    ("change", "kept"),
    [
        ("title = '가끔씩'", False),
        ("artist = '크러쉬'", False),
        ("duration_ms = 200000", False),
        ("source = '벅스'", False),
        ("album_id = 2", False),
        ("lyrics = '다른 가사'", True),
        ("title = title", True),
    ],
)
def test_stamp_is_cleared_only_when_names_change(conn, change, kept):
    put(conn, "하나")
    put(conn, "둘")
    conn.execute("DELETE FROM track WHERE track_id = 2")
    conn.execute("UPDATE track SET verified_at = now()")
    conn.execute(f"UPDATE track SET {change}")
    assert stamps(conn) == [kept]


def test_judge_answers_are_limited(conn):
    track_id = put(conn, "하나")
    edit = "INSERT INTO lyrics_edit VALUES (%s, 1, '할께', '할게', true, %s)"
    conn.execute(edit, (track_id, "맞음"))
    conn.execute(edit, (track_id, None))
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(edit, (track_id, "아마"))
