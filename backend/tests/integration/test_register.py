"""DB 저장 시험."""

import psycopg
import pytest
from fakes import PNG

from ptah import register
from ptah.inbox import read_inbox

pytestmark = pytest.mark.usefixtures("stamped")


def test_save_twice_changes_nothing(box, conn):
    song = read_inbox(box()).songs[0]
    assert [register.save(conn, song), register.save(conn, song)] == [
        "새로 넣음",
        "그대로",
    ]


def test_save_applies_rules_and_keeps_raw(box, conn):
    register.save(conn, read_inbox(box(words="가  나 \n\n\n\n다’s")).songs[0])
    row = conn.execute("SELECT lyrics, lyrics_raw FROM track").fetchone()
    assert row == ("가 나\n\n다's", "가  나 \n\n\n\n다’s")


def test_edited_file_updates_song(box, conn):
    root = box()
    register.save(conn, read_inbox(root).songs[0])
    (root / "가사" / "가끔.txt").write_text("고친 가사", encoding="utf-8")
    assert register.save(conn, read_inbox(root).songs[0]) == "고침"
    assert conn.execute("SELECT lyrics FROM track").fetchall() == [("고친 가사",)]


def test_new_art_leaves_no_orphan_album(box, conn):
    root = box()
    register.save(conn, read_inbox(root).songs[0])
    (root / "앨범아트" / "가끔 - Single.jfif").write_bytes(PNG)
    register.save(conn, read_inbox(root).songs[0])
    assert conn.execute("SELECT art_mime FROM album").fetchall() == [("image/png",)]


def test_same_album_is_stored_once(box, conn):
    box("노래1/가//OST///3:00", "가-노래1", 180, "노래1", "OST")
    root = box("노래2/나//OST///3:00", "나-노래2", 180, "노래2", None)
    for s in read_inbox(root).songs:
        register.save(conn, s)
    assert conn.execute("SELECT count(*) FROM album").fetchone() == (1,)


def test_not_an_image_is_refused(box, conn):
    with pytest.raises(psycopg.errors.IntegrityError):
        register.save(conn, read_inbox(box(image=b"<html>")).songs[0])
    assert conn.execute("SELECT count(*) FROM album").fetchone() == (0,)


def test_empty_lyrics_means_instrumental(box, conn):
    register.save(conn, read_inbox(box(words="")).songs[0])
    assert conn.execute("SELECT lyrics FROM track").fetchone() == ("",)
