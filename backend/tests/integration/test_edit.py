"""곡을 번호로 고친다. 이름을 고쳐도 새 곡이 생기지 않고 완성본이 따라간다."""

import io
import os

import pytest
from fakes import PNG, mp3, songs, spelling
from mutagen.id3 import ID3

from ptah import cloud, export, finish, register
from ptah import mp3 as tags
from ptah.cloud import step
from ptah.ingest import NO_READ, Problem

pytestmark = pytest.mark.usefixtures("stamped")


def edit(store, track_id=1, **change):
    values = {
        "title": "말랑",
        "artist": "Tokki",
        "album": "말랑 - Single",
        "duration_ms": 263000,
        "source": "애플",
        "lyrics_raw": "첫 줄\n둘째 줄",
    } | change
    return register.update(store, track_id, **values)


def one(store):
    return store.one("song", track_id=1)


def stamp(store):
    store.run(step("verify", ids=[1]))


def test_renaming_does_not_make_a_new_song(box, store):
    register.save(store, songs(box())[0])
    assert edit(store, title="말랑은") == "고침"
    assert [(r["track_id"], r["title"]) for r in store.rows("songs")] == [(1, "말랑은")]


def test_same_values_change_nothing(box, store):
    register.save(store, songs(box())[0])
    assert edit(store) == "그대로"


def test_edit_checks_length_against_the_same_mp3(box, store):
    register.save(store, songs(box())[0])
    with pytest.raises(Problem, match="초 달라요"):
        edit(store, title="말랑은", duration_ms=265000)
    assert one(store)["title"] == "말랑"


def test_one_second_rule_at_edit(box, store):
    """적은 길이는 mp3 길이와 999ms까지 다를 수 있다. 딱 1초는 안 된다."""
    register.save(store, songs(box())[0])
    ms = one(store)["mp3_ms"]
    for gap in (1000, -1000):
        with pytest.raises(Problem, match="1.0초 달라요"):
            edit(store, duration_ms=ms + gap)
    assert edit(store, duration_ms=ms + 999) == "고침"
    assert edit(store, duration_ms=ms - 999) == "고침"
    assert one(store)["duration_ms"] == ms - 999


def test_edit_of_missing_number_says_so(store):
    with pytest.raises(Problem, match="없는 곡"):
        edit(store)


def test_edit_clears_the_stamp_and_replaces_art(box, store, tmp_path):
    register.save(store, songs(box())[0])
    assert one(store)["verified"] == 1
    picture = tmp_path / "새 그림.png"
    picture.write_bytes(PNG)
    edit(store, artist="토끼구름", art=picture)
    row = one(store)
    assert row["verified"] == 0
    assert store.one("album_art", album_id=row["album_id"])["mime"] == "image/png"
    assert store.one("status")["albums"] == 1
    assert store.one("album_art", album_id=1) is None  # 옛 앨범은 남지 않는다


@pytest.mark.parametrize(
    ("change", "kept"),
    [
        ({"title": "말랑씩"}, False),
        ({"artist": "토끼구름"}, False),
        ({"source": "벅스"}, False),
        ({"album": "다른 앨범"}, False),
        ({"lyrics_raw": "다른 가사"}, True),
        ({}, True),
    ],
)
def test_stamp_is_cleared_only_when_names_change(box, store, change, kept):
    """모든 길에서 지우는 것은 D1 트리거다(worker/test/schema.test.ts의 8)."""
    register.save(store, songs(box())[0])
    edit(store, **change)
    assert bool(one(store)["verified"]) is kept


def test_new_mp3_replaces_the_sound(box, store, tmp_path):
    register.save(store, songs(box())[0])
    other = tmp_path / "다시 뜬.mp3"
    other.write_bytes(mp3(200))
    with pytest.raises(Problem, match="초 달라요"):  # 적은 길이 4:23과 맞지 않는다
        edit(store, new_mp3=other)
    assert edit(store, new_mp3=other, duration_ms=200000) == "고침"
    row = one(store)
    assert row["mp3_key"] == cloud.sha256_file(other)
    assert row["sound_sha256"] == tags.sound(other)
    assert abs(row["mp3_ms"] - 200000) < 1000 and row["mp3_done"] == 0


def test_unreadable_new_files_show_a_reason(box, store, tmp_path):
    register.save(store, songs(box())[0])
    picture = tmp_path / "잠긴 그림.png"
    picture.write_bytes(PNG)
    os.chmod(picture, 0)
    try:
        with pytest.raises(Problem, match=NO_READ):
            edit(store, art=picture)
    finally:
        os.chmod(picture, 0o644)
    with pytest.raises(Problem, match="찾지 못했어요"):
        edit(store, art=tmp_path / "없는 그림.png")


def test_finished_mp3_follows_the_new_name(box, store):
    register.save(store, songs(box())[0])
    list(register.polish_all(store, spelling(), "m"))
    assert [m.did for m in finish.finish_all(store)] == ["만듦"]
    first = one(store)
    edit(store, title="말랑은")
    stamp(store)
    list(register.polish_all(store, spelling(), "m"))
    made = list(finish.finish_all(store))
    assert [(m.name, m.did) for m in made] == [("Tokki-말랑은.mp3", "고침")]
    assert [i.name for i in export.finished(store)] == ["Tokki-말랑은.mp3"]
    row = one(store)
    # 태그만 새로 썼다: 소리 지문은 넣은 mp3와 같고 파일은 바뀌었다
    assert row["sound_sha256"] == first["sound_sha256"]
    assert row["mp3_key"] != first["mp3_key"]
    data = store.get(row["mp3_key"])
    assert str(ID3(io.BytesIO(data)).getall("TIT2")[0]) == "말랑은"
