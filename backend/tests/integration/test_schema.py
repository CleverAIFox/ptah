"""표가 지키는 것 시험. PostgreSQL이 지키던 것을 SQLite에서 하나씩 다시 확인한다.

곡은 SQL로 바로 넣는다. 등록 명령으로 넣는 시험은 등록 코드와 함께 둔다.
docs/adr/0009의 「지키던 것」 표와 같은 순서다.
"""

import sqlite3
import unicodedata

import pytest
from fakes import JPEG, PNG

from ptah import db

ALBUM = (
    "INSERT INTO album (album_id, title, art)"
    " VALUES ((SELECT n FROM free_album_id), ?, ?) RETURNING album_id"
)
TRACK = (
    "INSERT INTO track (track_id, album_id, title, artist, duration_ms, source,"
    " lyrics_raw, lyrics) VALUES ((SELECT n FROM free_track_id), ?, ?, ?, ?, ?, ?, ?)"
    " RETURNING track_id"
)


def put(c, title, art=JPEG, artist="가", ms=180000, source="애플", raw="", lyrics=""):
    (album_id,) = c.execute(ALBUM, (title, art + title.encode())).fetchone()
    row = (album_id, title, artist, ms, source, raw, lyrics)
    (track_id,) = c.execute(TRACK, row).fetchone()
    return track_id


def stamps(c):
    return [
        v is not None
        for (v,) in c.execute("SELECT verified_at FROM track ORDER BY track_id")
    ]


BAD_NAMES = [
    "",
    " 앞",
    "뒤 ",
    "줄\n바꿈",
    "탭\t",
    "숨은\u00a0공백",
    "숨은\u200b공백",
    "\ufeff표시",
    "줄\u2028구분",
    "지움\x7f",
    unicodedata.normalize("NFD", "자모"),
]


# 1. 이름 칸: 빈칸, 앞뒤 공백, 숨은 공백, 자모 분리(NFD)


@pytest.mark.parametrize("bad", BAD_NAMES)
@pytest.mark.parametrize("column", ["album", "title", "artist", "keep"])
def test_names_must_be_clean(conn, bad, column):
    with pytest.raises(sqlite3.IntegrityError, match="clean"):
        if column == "album":
            conn.execute(ALBUM, (bad, JPEG))
        elif column == "keep":
            conn.execute("INSERT INTO lyrics_keep VALUES (?)", (bad,))
        else:
            (album_id,) = conn.execute(ALBUM, ("앨범", JPEG)).fetchone()
            names = {"title": "곡", "artist": "가", column: bad}
            row = (album_id, names["title"], names["artist"], 180000, "애플", "", "")
            conn.execute(TRACK, row)


def test_clean_names_go_in(conn):
    assert put(conn, "가끔 (Feat. 크러쉬) - Single", artist="AKMU & 아이유") == 1


def test_names_stay_clean_when_changed(conn):
    put(conn, "하나")
    with pytest.raises(sqlite3.IntegrityError, match="clean"):
        conn.execute(
            "UPDATE track SET title = ?", (unicodedata.normalize("NFD", "둘"),)
        )


# 2. 가사: 숨은 공백, 줄 끝 공백, 빈 줄 셋, 앞뒤 빈 줄, NFD


@pytest.mark.parametrize(
    "bad",
    [
        "가\r\n나",
        "가\t나",
        "가\u00a0나",
        "가\u200b나",
        " 가",
        "가 ",
        "가 \n나",
        "가\n 나",
        "가  나",
        "가\n\n\n나",
        "\n가",
        "가\n",
        unicodedata.normalize("NFD", "가사"),
    ],
)
def test_lyrics_must_be_clean(conn, bad):
    with pytest.raises(sqlite3.IntegrityError, match="lyrics_is_clean"):
        put(conn, "곡", raw=bad, lyrics=bad)


def test_clean_lyrics_go_in(conn):
    assert put(conn, "곡", raw="가 나\n\n다", lyrics="가 나\n\n다") == 1


# 3. 연주곡: 가사가 비었으면 원본도 비었다


def test_empty_lyrics_only_for_instrumentals(conn):
    put(conn, "연주곡", raw=" \n\t", lyrics="")
    with pytest.raises(sqlite3.IntegrityError, match="instrumental"):
        put(conn, "노래", raw="가사", lyrics="")


# 4. 가수와 곡명이 같은 곡은 하나(대소문자 무시, 한글 포함)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (("Crush", "가끔"), ("crush", "가끔")),
        (("아이유", "Love"), ("아이유", "LOVE")),
        (("Beyoncé", "Halo"), ("BEYONCÉ", "halo")),
        (("가수", "곡"), ("가수", "곡")),
    ],
)
def test_same_artist_and_title_once(conn, first, second):
    put(conn, first[1], artist=first[0])
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        (album_id,) = conn.execute(ALBUM, ("다른 앨범", PNG)).fetchone()
        row = (album_id, second[1], second[0], 180000, "애플", "", "")
        conn.execute(TRACK, row)


def test_different_songs_of_one_artist(conn):
    put(conn, "가끔", artist="Crush")
    assert put(conn, "가끔은", artist="Crush") == 2


# 5. 길이, 출처, 그림, 판정 값, 칸 종류


@pytest.mark.parametrize(
    ("ms", "ok"), [(29999, False), (30000, True), (1800000, True), (1800001, False)]
)
def test_length_range(conn, ms, ok):
    if ok:
        put(conn, "곡", ms=ms)
    else:
        with pytest.raises(sqlite3.IntegrityError, match="track_duration"):
            put(conn, "곡", ms=ms)


def test_source_is_apple_or_bugs(conn):
    put(conn, "하나", source="벅스")
    with pytest.raises(sqlite3.IntegrityError, match="track_source"):
        put(conn, "둘", source="멜론")


@pytest.mark.parametrize("art", [b"GIF89a", b"<html>", b"\xff\xd8", b""])
def test_art_must_be_jpeg_or_png(conn, art):
    with pytest.raises(sqlite3.IntegrityError, match="art_mime"):
        conn.execute(ALBUM, ("앨범", art))


def test_art_kind_comes_from_the_bytes(conn):
    conn.execute(ALBUM, ("가", JPEG))
    conn.execute(ALBUM, ("나", PNG))
    rows = conn.execute("SELECT art_mime FROM album ORDER BY album_id").fetchall()
    assert rows == [("image/jpeg",), ("image/png",)]


def test_same_album_is_one_row(conn):
    conn.execute(ALBUM, ("앨범", JPEG))
    conn.execute(ALBUM, ("앨범", PNG))  # 이름만 같고 그림이 다르면 다른 앨범
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        conn.execute(ALBUM, ("앨범", JPEG))


def test_judge_answers_are_limited(conn):
    track_id = put(conn, "하나")
    edit = (
        "INSERT INTO lyrics_edit (track_id, line_no, before, after, applied, verdict)"
        " VALUES (?, 1, '할께', '할게', 1, ?)"
    )
    for ok in ("맞음", "틀림", "모름", "규칙", None):
        conn.execute(edit, (track_id, ok))
    with pytest.raises(sqlite3.IntegrityError, match="lyrics_edit_verdict"):
        conn.execute(edit, (track_id, "아마"))
    with pytest.raises(sqlite3.IntegrityError, match="lyrics_edit_applied"):
        conn.execute(
            "INSERT INTO lyrics_edit (track_id, line_no, before, after, applied)"
            " VALUES (?, 1, 'a', 'b', 2)",
            (track_id,),
        )


def test_columns_keep_their_kind(conn):
    """STRICT: 숫자 칸에 글을 넣지 못한다."""
    with pytest.raises(sqlite3.IntegrityError, match="cannot store"):
        put(conn, "곡", ms="3분")  # pyright: ignore[reportArgumentType]


# 6. 앨범과 곡, 고친 말은 서로 맞물린다(외래 키)


def test_song_needs_its_album(conn):
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute(TRACK, (99, "곡", "가", 180000, "애플", "", ""))


def test_album_with_songs_is_not_removed(conn):
    put(conn, "하나")
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute("DELETE FROM album")


def test_removing_a_song_removes_its_edits(conn):
    track_id = put(conn, "하나")
    conn.execute(
        "INSERT INTO lyrics_edit (track_id, line_no, before, after, applied)"
        " VALUES (?, 1, 'a', 'b', 1)",
        (track_id,),
    )
    conn.execute("DELETE FROM track")
    assert conn.execute("SELECT count(*) FROM lyrics_edit").fetchone() == (0,)


# 7. 표기를 고치면 확인 도장이 지워진다


@pytest.mark.parametrize(
    ("change", "kept"),
    [
        ("title = '가끔씩'", False),
        ("artist = '크러쉬'", False),
        ("duration_ms = 200000", False),
        ("source = '벅스'", False),
        ("album_id = 2", False),
        ("lyrics = '다른 가사'", True),
        ("lyrics_made = 'x'", True),
        ("title = title", True),
    ],
)
def test_stamp_is_cleared_only_when_names_change(conn, change, kept):
    put(conn, "하나")
    put(conn, "둘")
    conn.execute("DELETE FROM track WHERE track_id = 2")
    conn.execute(f"UPDATE track SET verified_at = {db.NOW}")
    conn.execute(f"UPDATE track SET {change}")
    assert stamps(conn) == [kept]


def test_changing_a_song_touches_updated_at(conn):
    put(conn, "하나")
    conn.execute("UPDATE track SET updated_at = '2000-01-01 00:00:00.000'")
    conn.execute("UPDATE track SET lyrics_made = 'x'")
    (when,) = conn.execute("SELECT updated_at FROM track").fetchone()
    assert when > "2026"


def test_stamp_must_be_a_time(conn):
    put(conn, "하나")
    with pytest.raises(sqlite3.IntegrityError, match="track_verified_at"):
        conn.execute("UPDATE track SET verified_at = '어제'")


# 8. 번호는 1부터, 빈 번호 중 가장 작은 것부터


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
    with pytest.raises(sqlite3.IntegrityError, match="track_duration"):
        put(conn, "짧음", ms=1)
    assert put(conn, "둘") == 2


@pytest.mark.parametrize("number", ["NULL", "5", "1"])
def test_any_other_number_is_refused(conn, number):
    put(conn, "하나")
    with pytest.raises(sqlite3.IntegrityError, match="album_number"):
        conn.execute(
            f"INSERT INTO album (album_id, title, art) VALUES ({number}, '둘', ?)",
            (PNG,),
        )


def test_numbers_are_not_changed_later(conn):
    put(conn, "하나")
    with pytest.raises(sqlite3.IntegrityError, match="track_number"):
        conn.execute("UPDATE track SET track_id = 7")
