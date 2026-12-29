"""고치기, 지우기, 되돌리기와 mp3 다시 만들기. 지어낸 곡과 가짜 mp3로 본다."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fakes import mp3 as fake_mp3

from ptah import edits, mp3
from ptah.finish import fingerprint
from ptah.ingest import mp3_seconds
from ptah.library import Change, Library, Mp3, NewSong
from ptah.objects import DirObjects, sha256_file

from .test_library import JPEG, PNG, lib  # noqa: F401 - 픽스처

__all__ = ["lib"]


def made(objects: DirObjects, tmp_path: Path, title: str, artist: str) -> NewSong:
    src = tmp_path / f"{artist}-{title}-src.mp3"
    src.write_bytes(fake_mp3(180))
    out = tmp_path / f"{artist}-{title}.mp3"
    tags = mp3.Tags(title, artist, "앨범", "가사", JPEG, "image/jpeg")
    mp3.make(src, out, tags)
    key = sha256_file(out)
    size = objects.put(key, out)
    ms = round(mp3_seconds(out) * 1000)
    m = Mp3(
        key,
        size,
        ms,
        fingerprint(tags, hashlib.sha256(JPEG).hexdigest()),
        mp3.sound(out),
    )
    return NewSong(
        title, artist, "앨범", JPEG, "image/jpeg", ms, "애플", "가사", "가사", "판", m
    )


@pytest.fixture
def setup(lib: Library, tmp_path: Path) -> tuple[Library, DirObjects, list[int]]:
    objects = DirObjects(tmp_path / "objects")
    songs = [made(objects, tmp_path, t, "갑") for t in ("가", "나")]
    return lib, objects, lib.add(songs)


def test_edit_rebuilds_and_undo_cleans(setup, tmp_path: Path) -> None:  # noqa: ANN001
    lib, objects, (a, b) = setup
    old = {r["track_id"]: r["mp3_key"] for r in lib.songs()}
    change = edits.edit(
        lib,
        objects,
        [a, b],
        Change(artist="  을 "),
        where=edits.Where(tmp_path / "j", tmp_path / "w"),
    )
    rows = {r["track_id"]: r for r in lib.songs()}
    assert rows[a]["artist"] == "을" and rows[a]["mp3_key"] != old[a]
    path = tmp_path / "check.mp3"
    objects.download(rows[a]["mp3_key"], path)
    assert (
        mp3.check(path, mp3.Tags("가", "을", "앨범", "가사", JPEG, "image/jpeg")) == []
    )
    assert len(objects.list()) == 4  # 옛 mp3는 되돌리기를 위해 남는다
    edits.undo(lib, objects, change)
    assert {r["track_id"]: r["mp3_key"] for r in lib.songs()} == old
    assert set(objects.list()) == set(old.values())
    assert list((tmp_path / "w").iterdir()) == []  # 작업 폴더를 남기지 않는다


def test_same_tags_do_not_rebuild(setup, tmp_path: Path) -> None:  # noqa: ANN001
    lib, objects, (a, _b) = setup
    before = objects.requests
    edits.edit(
        lib,
        objects,
        [a],
        Change(source="벅스"),
        where=edits.Where(tmp_path / "j", tmp_path / "w"),
    )
    assert objects.requests == before  # 받지도 올리지도 않았다
    row = lib.song(a)
    assert row is not None and row["source"] == "벅스"


def test_one_failure_cancels_all(setup, tmp_path: Path) -> None:  # noqa: ANN001
    lib, objects, (a, b) = setup
    real = objects.download
    calls = {"n": 0}

    def flaky(key: str, target: Path) -> int:
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("끊김")
        return real(key, target)

    objects.download = flaky  # type: ignore[method-assign]
    keys = set(objects.list())
    with pytest.raises(OSError):
        edits.edit(
            lib,
            objects,
            [a, b],
            Change(album="새 앨범"),
            where=edits.Where(tmp_path / "j", tmp_path / "w"),
        )
    assert {r["album"] for r in lib.songs()} == {"앨범"}
    assert set(objects.list()) == keys  # 먼저 올린 새 mp3도 치웠다
    assert lib.last_change() is None


def test_new_art_and_lyrics(setup, tmp_path: Path) -> None:  # noqa: ANN001
    lib, objects, (a, _b) = setup
    edits.edit(
        lib,
        objects,
        [a],
        Change(art=PNG, art_mime="image/png", lyrics="새  가사 \n"),
        where=edits.Where(tmp_path / "j", tmp_path / "w"),
    )
    row = lib.song(a)
    assert (
        row is not None
        and row["lyrics"] == "새 가사"
        and row["art_mime"] == "image/png"
    )
    path = tmp_path / "c.mp3"
    objects.download(row["mp3_key"], path)
    assert (
        mp3.check(path, mp3.Tags("가", "갑", "앨범", "새 가사", PNG, "image/png")) == []
    )


def test_preview_shows_only_changes(setup) -> None:  # noqa: ANN001
    lib, _objects, _ids = setup
    rows = lib.songs()
    plan = edits.preview(rows, edits.clean_change(Change(artist="갑", album="새")))
    assert [(p.field, p.before, p.after) for p in plan] == [("album", "앨범", "새")] * 2


def test_delete_and_undo_blocked_reason(setup, tmp_path: Path) -> None:  # noqa: ANN001
    lib, objects, (a, _b) = setup
    gone = edits.delete(lib, [a])
    lib.add([made(objects, tmp_path, "가", "갑")])
    with pytest.raises(edits.EditProblem, match="같은 이름의 곡이 이미 있어"):
        edits.undo(lib, objects, gone)
