"""곡을 번호로 고친다. 이름을 고쳐도 새 곡이 생기지 않고 mp3가 따라간다."""

import pytest
from fakes import JPEG, PNG, spelling

from ptah import db, finish, register
from ptah.home import Folders
from ptah.inbox import Problem, read_inbox

pytestmark = pytest.mark.usefixtures("stamped")


def edit(conn, root, **change):
    values = {
        "title": "가끔",
        "artist": "Crush",
        "album": "가끔 - Single",
        "duration_ms": 263000,
        "source": "애플",
        "lyrics_raw": "첫 줄\n둘째 줄",
        "art": JPEG,
    } | change
    return register.update(conn, root, 1, **values)


def test_renaming_does_not_make_a_new_song(box, conn):
    root = box()
    register.save(conn, read_inbox(root).songs[0])
    assert edit(conn, root, title="가끔은") == "고침"
    assert conn.execute("SELECT track_id, title FROM track").fetchall() == [
        (1, "가끔은")
    ]


def test_folder_add_after_rename_keeps_the_screen_edit(box, conn):
    root = box()
    register.save(conn, read_inbox(root).songs[0])
    edit(conn, root, title="가끔은")
    assert register.save(conn, read_inbox(root).songs[0]) == "그대로"
    assert conn.execute("SELECT count(*), min(title) FROM track").fetchone() == (
        1,
        "가끔은",
    )


def test_edit_checks_length_against_the_same_mp3(box, conn):
    root = box()
    register.save(conn, read_inbox(root).songs[0])
    with pytest.raises(Problem, match="초 다릅니다"):
        edit(conn, root, title="가끔은", duration_ms=265000)
    assert conn.execute("SELECT title FROM track").fetchone() == ("가끔",)


def test_edit_of_missing_number_says_so(box, conn):
    root = box()
    with pytest.raises(Problem, match="없는 곡"):
        edit(conn, root)


def test_edit_clears_the_stamp_and_replaces_art(box, conn):
    root = box()
    register.save(conn, read_inbox(root).songs[0])
    conn.execute(f"UPDATE track SET verified_at = {db.NOW}")
    edit(conn, root, artist="크러쉬", art=PNG)
    row = conn.execute(
        "SELECT verified_at, art_mime FROM track JOIN album USING (album_id)"
    ).fetchone()
    assert row == (None, "image/png")
    assert conn.execute("SELECT count(*) FROM album").fetchone() == (1,)


def test_finished_mp3_follows_the_new_name(box, conn, tmp_path):
    root = box()
    where = Folders(root, tmp_path / "완성")
    register.save(conn, read_inbox(root).songs[0])
    list(register.polish_all(conn, spelling(), "m"))
    assert [m.did for m in finish.finish_all(conn, where)] == ["만듦"]
    edit(conn, root, title="가끔은")
    conn.execute(f"UPDATE track SET verified_at = {db.NOW}")
    list(register.polish_all(conn, spelling(), "m"))
    made = list(finish.finish_all(conn, where))
    assert [(m.name, m.did) for m in made] == [("Crush-가끔은.mp3", "고침")]
    assert sorted(p.name for p in where.done.iterdir()) == ["Crush-가끔은.mp3"]
    assert finish.strangers(conn, where) == []
