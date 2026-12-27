"""확인 도장. 도장 없는 곡은 가사와 mp3로 넘어가지 않는다."""

import sqlite3

import pytest
from fakes import PNG, spelling

from ptah import finish, register
from ptah.home import Folders
from ptah.inbox import read_inbox


def load(conn, root):
    return [register.save(conn, song) for song in read_inbox(root).songs]


def stamps(conn):
    return [
        v is not None
        for (v,) in conn.execute("SELECT verified_at FROM track ORDER BY track_id")
    ]


def test_nothing_moves_without_a_stamp(conn, box, tmp_path):
    root = box(line="가끔/Crush//가끔 - Single///4:23////벅스")
    where = Folders(root, tmp_path / "완성")
    load(conn, root)
    [(track_id, line)] = register.unverified(conn)
    assert line == "가끔/Crush//가끔 - Single///4:23////벅스"
    assert list(register.polish_all(conn, spelling(), "m")) == []
    assert register.verify(conn, [track_id]) == []
    assert register.unverified(conn) == []
    assert len(list(register.polish_all(conn, spelling(), "m"))) == 1
    assert len(list(finish.finish_all(conn, where))) == 1
    conn.execute("UPDATE track SET source = '애플'")  # 표기를 고치면 다시 확인한다
    assert list(finish.finish_all(conn, where)) == []


@pytest.mark.parametrize(
    ("change", "kept"),
    [
        ("title = '가끔씩'", False),
        ("artist = '크러쉬'", False),
        ("duration_ms = 200000", False),
        ("source = '벅스'", False),
        ("lyrics = '다른 가사'", True),
        ("title = title", True),
    ],
)
def test_stamp_is_cleared_only_when_names_change(conn, box, change, kept):
    load(conn, box())
    register.verify(conn, [register.unverified(conn)[0][0]])
    conn.execute(f"UPDATE track SET {change}")
    assert stamps(conn) == [kept]


def test_new_album_clears_the_stamp(conn, box):
    root = box()
    load(conn, root)
    register.verify(conn, [register.unverified(conn)[0][0]])
    (root / "앨범아트" / "가끔 - Single.jfif").write_bytes(PNG)
    assert load(conn, root) == ["고침"] and stamps(conn) == [False]


def test_one_wrong_number_stamps_nothing(conn, box):
    load(conn, box())
    track_id = register.unverified(conn)[0][0]
    assert register.verify(conn, [track_id, 999]) == [999]
    assert stamps(conn) == [False]


def test_numbers_have_no_holes_and_album_is_stored_once(conn, box):
    for title in ("하나", "둘"):
        root = box(f"{title}/가//앨범///3:00", f"가-{title}", 180, title, "앨범")
    for _ in range(3):
        load(conn, root)
    root = box("셋/가//앨범///3:00", "가-셋", 180, "셋", "앨범")
    load(conn, root)
    ids = [n for (n,) in conn.execute("SELECT track_id FROM track ORDER BY 1")]
    assert ids == [1, 2, 3]
    assert conn.execute("SELECT count(*), max(album_id) FROM album").fetchone() == (
        1,
        1,
    )


def test_freed_number_is_used_first(conn, box):
    for title in ("하나", "둘", "셋"):
        root = box(f"{title}/가//{title}///3:00", f"가-{title}", 180, title, title)
    load(conn, root)
    conn.execute("DELETE FROM track WHERE title = '둘'")
    conn.execute("DELETE FROM album WHERE title = '둘'")
    root = box("넷/가//넷///3:00", "가-넷", 180, "넷", "넷")
    lines = (root / "노래.txt").read_text(encoding="utf-8").splitlines()
    (root / "노래.txt").write_text("\n".join([lines[-1], *lines[:-1]]), "utf-8")
    load(conn, root)
    rows = conn.execute(
        "SELECT track_id, album_id, title FROM track ORDER BY track_id"
    ).fetchall()
    assert rows == [(1, 1, "하나"), (2, 2, "넷"), (3, 3, "셋"), (4, 4, "둘")]


def test_failed_song_leaves_no_hole(conn, box):
    load(conn, box())
    with pytest.raises(sqlite3.IntegrityError, match="track_duration"):
        conn.execute(
            "INSERT INTO track (track_id, album_id, title, artist, duration_ms,"
            " source, lyrics_raw, lyrics) VALUES ((SELECT n FROM free_track_id),"
            " 1, '짧음', '가', 1, '애플', '', '')"
        )
    root = box("둘/가//둘///3:00", "가-둘", 180, "둘", "둘")
    load(conn, root)
    assert conn.execute("SELECT max(track_id) FROM track").fetchone() == (2,)


def test_lowest_number_comes_first(conn, box):
    load(conn, box())
    insert = (
        "INSERT INTO album (album_id, title, art)"
        " VALUES ((SELECT n FROM free_album_id), ?, ?) RETURNING album_id"
    )
    for title in "가나다":
        conn.execute(insert, (title, PNG))
    conn.execute("DELETE FROM album WHERE title IN ('가', '나')")
    ids = [conn.execute(insert, (t, PNG)).fetchone()[0] for t in "라마바"]
    assert ids == [2, 3, 5]
