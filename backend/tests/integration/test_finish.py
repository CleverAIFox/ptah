"""DB에서 완성된 mp3까지."""

import pytest
from fakes import mp3, spelling

from ptah import db, finish, register
from ptah.home import Folders
from ptah.inbox import read_inbox

pytestmark = pytest.mark.usefixtures("stamped")


@pytest.fixture
def ready(conn, box, tmp_path):
    where = Folders(box(words="너를 만난게"), tmp_path / "완성")

    def load():
        for song in read_inbox(where.raw).songs:
            register.save(conn, song)
        list(register.polish_all(conn, spelling(), "m"))

    load()
    return where, load


def did(conn, where):
    return [(m.name, m.did, m.notes) for m in finish.finish_all(conn, where)]


def test_only_changed_songs_are_written_again(conn, ready):
    where, _ = ready
    name = "Crush-가끔.mp3"
    assert did(conn, where) == [(name, "만듦", [])]
    first = (where.done / name).stat().st_mtime_ns
    assert did(conn, where) == [(name, "그대로", [])]
    assert (where.done / name).stat().st_mtime_ns == first
    register.keep_word(conn, "만난게")
    assert did(conn, where) == []  # 다시 다듬기 전에는 건드리지 않는다
    list(register.polish_all(conn, spelling(), "m"))
    (where.raw / "노래" / name).unlink()  # raw를 지운 뒤에도 고칠 수 있다
    assert did(conn, where) == [(name, "고침", [])]
    assert did(conn, where) == [(name, "그대로", [])]


def test_replaced_raw_sound_is_used(conn, ready):
    where, _ = ready
    did(conn, where)
    (where.raw / "노래" / "Crush-가끔.mp3").write_bytes(mp3(264))
    assert did(conn, where)[0][1] == "고침"


def test_unpolished_missing_and_unknown_files(conn, ready):
    where, _ = ready
    conn.execute("UPDATE track SET lyrics_made = NULL")
    assert did(conn, where) == []
    conn.execute("UPDATE track SET lyrics_made = 'x'")
    (where.raw / "노래" / "Crush-가끔.mp3").unlink()
    assert did(conn, where)[0][1:] == ("실패", ["mp3가 없습니다"])
    (where.done / "남의-곡.mp3").write_bytes(mp3(30))
    assert finish.strangers(conn, where) == ["남의-곡.mp3"]


def test_spacing_only_rename_leaves_one_file(conn, ready):
    where, _ = ready
    did(conn, where)
    conn.execute("UPDATE track SET title = '가 끔'")
    conn.execute(f"UPDATE track SET verified_at = {db.NOW}")
    assert did(conn, where)[0][1] == "고침"
    assert [p.name for p in where.done.iterdir()] == ["Crush-가 끔.mp3"]
