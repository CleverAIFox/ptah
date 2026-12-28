"""D1의 값에서 완성된 mp3(R2)까지."""

import io

import pytest
from fakes import mp3, songs, spelling
from mutagen.id3 import ID3

from ptah import cloud, export, finish, register
from ptah import mp3 as tags
from ptah.cloud import step

pytestmark = pytest.mark.usefixtures("stamped")
NAME = "Tokki-말랑.mp3"


@pytest.fixture
def ready(store, box):
    root = box(words="너를 만난게")

    def load():
        for song in songs(root):
            register.save(store, song)
        list(register.polish_all(store, spelling(), "m"))

    load()
    return root, load


def did(store):
    return [(m.name, m.did, m.notes) for m in finish.finish_all(store)]


def one(store):
    return store.one("song", track_id=1)


def test_only_changed_songs_are_written_again(store, ready):
    root, _ = ready
    assert did(store) == [(NAME, "만듦", [])]
    first = one(store)["mp3_key"]
    assert did(store) == [(NAME, "그대로", [])]  # 두 번째는 모두 그대로다
    assert one(store)["mp3_key"] == first
    register.keep_word(store, "만난게")
    assert did(store) == []  # 다시 다듬기 전에는 건드리지 않는다
    list(register.polish_all(store, spelling(), "m"))
    (root / NAME).unlink()  # 넣은 파일을 지운 뒤에도 고칠 수 있다(원본은 R2에 있다)
    assert did(store) == [(NAME, "고침", [])]
    assert did(store) == [(NAME, "그대로", [])]


def test_finished_copy_is_checked_and_keeps_the_sound(store, ready):
    root, _ = ready
    did(store)
    row = one(store)
    data = store.get(row["mp3_key"])
    assert row["mp3_done"] == 1
    assert tags.sound(root / NAME) == row["sound_sha256"]
    id3 = ID3(io.BytesIO(data))
    assert str(id3.getall("TIT2")[0]) == "말랑"
    assert id3.getall("USLT")[0].text == "너를 만난 게"
    assert id3.getall("APIC")[0].data == (root / "말랑 - Single.jfif").read_bytes()
    # 넣은 mp3는 R2에 그대로 남는다(완성본은 새 파일이다)
    assert store.one("file", file_key=cloud.sha256_file(root / NAME))


def test_replaced_sound_is_used(store, ready):
    root, load = ready
    did(store)
    (root / NAME).write_bytes(mp3(263.5))
    load()
    assert one(store)["mp3_done"] == 0  # mp3를 바꾸면 완성본이 아니다
    assert did(store)[0][1] == "만듦"
    assert one(store)["sound_sha256"] == tags.sound(root / NAME)


def test_unpolished_song_waits(store, box):
    register.save(store, songs(box())[0])
    assert finish.ready(store) == []
    assert did(store) == []


def test_unverified_song_waits(store, box):
    register.save(store, songs(box())[0])
    register.update(  # 이름을 고치면 도장이 지워진다
        store,
        1,
        title="말랑은",
        artist="Tokki",
        album="말랑 - Single",
        duration_ms=263000,
        source="애플",
        lyrics_raw="첫 줄\n둘째 줄",
    )
    assert one(store)["verified"] == 0
    assert list(register.polish_all(store, spelling(), "m")) == []
    assert did(store) == []


def test_sound_must_match_what_was_put_in(store, ready, monkeypatch):
    """태그를 쓰다 소리 데이터가 달라지면 올리지 않고 지난 상태를 둔다."""
    real = tags.sound
    monkeypatch.setattr(
        finish.mp3,
        "sound",
        lambda path: "0" * 64 if path.name == "done.mp3" else real(path),
    )
    [(name, what, notes)] = did(store)
    assert (name, what) == (NAME, "실패")
    assert notes == ["넣은 mp3와 소리 데이터가 달라요"]
    assert one(store)["mp3_done"] == 0 and export.finished(store) == []


def test_spacing_only_rename_leaves_one_file(store, ready):
    did(store)
    register.update(
        store,
        1,
        title="가 끔",
        artist="Tokki",
        album="말랑 - Single",
        duration_ms=263000,
        source="애플",
        lyrics_raw="너를 만난게",
    )
    store.run(step("verify", ids=[1]))
    assert did(store)[0][1] == "고침"
    assert [i.name for i in export.finished(store)] == ["Tokki-가 끔.mp3"]


def test_mp3_command_counts(store, ready, capsys):
    from ptah import cli

    assert cli.main(["mp3"]) == 0
    assert "만듦 1, 고침 0, 그대로 0, 실패 0" in capsys.readouterr().out
    assert cli.main(["mp3"]) == 0
    assert "만듦 0, 고침 0, 그대로 1, 실패 0" in capsys.readouterr().out
