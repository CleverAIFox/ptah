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


# ── mp3 바꾸기(ADR-0014)
def _where(tmp_path: Path) -> edits.Where:
    return edits.Where(tmp_path / "j", tmp_path / "w", lambda _s: None)


def _new_mp3(tmp_path: Path, seconds: float = 180, take: int = 7) -> Path:
    folder = tmp_path / "새 mp3"
    folder.mkdir(exist_ok=True)
    path = folder / "갑-가 (새 녹음).mp3"
    path.write_bytes(fake_mp3(seconds, take))
    path.with_name(f"._{path.name}").write_bytes(b"apple double")
    return path


def test_replace_mp3_saves_backs_up_compares_and_deletes_the_pick(
    setup,
    tmp_path: Path,  # noqa: ANN001
) -> None:
    from ptah import archive, backup

    lib, objects, (a, b) = setup
    bucket = backup.DirBucket(tmp_path / "hf")
    archive.take(lib, objects, bucket)
    old = lib.song(a)
    assert old is not None
    new = _new_mp3(tmp_path)
    want_sound = mp3.sound(new)
    cs = edits.edit(
        lib,
        objects,
        [a],
        Change(artist="을"),
        where=_where(tmp_path),
        new_mp3=new,
        bucket=bucket,
    )
    row = lib.song(a)
    assert row is not None
    assert row["sound_sha256"] == want_sound and row["artist"] == "을"
    assert row["mp3_key"] != old["mp3_key"]
    path = tmp_path / "got.mp3"
    objects.download(row["mp3_key"], path)
    tags = mp3.Tags("가", "을", "앨범", "가사", JPEG, "image/jpeg")
    assert (
        mp3.check(path, tags) == [] and mp3.sound(path) == want_sound
    )  # 지금 값이 들었다
    saved = {r["track_id"]: r for r in backup.read(bucket).tables["track"]}
    assert saved[a]["sound_sha256"] == want_sound  # 백업까지 했다
    assert not new.exists() and not new.with_name(f"._{new.name}").exists()  # 고른 파일
    assert list((tmp_path / "j").glob("*.json")) == []
    edits.undo(lib, objects, cs, _where(tmp_path))  # 되돌리기 한 번에 둘 다
    back = lib.song(a)
    assert back is not None
    assert (back["mp3_key"], back["sound_sha256"], back["artist"]) == (
        old["mp3_key"],
        old["sound_sha256"],
        "갑",
    )
    assert row["mp3_key"] not in objects.list()  # 새 mp3는 치웠다


def test_replace_mp3_refuses_a_different_length(setup, tmp_path: Path) -> None:  # noqa: ANN001
    from ptah import backup

    lib, objects, (a, _b) = setup
    new = _new_mp3(tmp_path, seconds=200)  # 3:00과 20초 다르다
    before = lib.dump()
    with pytest.raises(edits.EditProblem, match="길이가 달라요. 다른 버전이면"):
        edits.edit(
            lib,
            objects,
            [a],
            Change(),
            where=_where(tmp_path),
            new_mp3=new,
            bucket=backup.DirBucket(tmp_path / "hf"),
        )
    assert lib.dump() == before and new.exists()  # 아무것도 바뀌지 않았다
    # 길이 칸을 맞게 고치면 저장된다
    edits.edit(
        lib,
        objects,
        [a],
        Change(duration_ms=200_000),
        where=_where(tmp_path),
        new_mp3=new,
        bucket=backup.DirBucket(tmp_path / "hf"),
    )
    row = lib.song(a)
    assert row is not None and row["duration_ms"] == 200_000


def test_replace_mp3_with_the_same_sound_says_nothing_to_change(
    setup,
    tmp_path: Path,  # noqa: ANN001
) -> None:
    from ptah import backup

    lib, objects, (a, _b) = setup
    same = tmp_path / "같은 소리.mp3"
    same.write_bytes(fake_mp3(180))  # setup의 곡과 같은 소리
    with pytest.raises(edits.EditProblem, match="소리가 같아요"):
        edits.edit(
            lib,
            objects,
            [a],
            Change(),
            where=_where(tmp_path),
            new_mp3=same,
            bucket=backup.DirBucket(tmp_path / "hf"),
        )
    assert same.exists()


def test_replace_with_44k_converts_and_judges_same_sound_after_converting(
    setup,
    tmp_path: Path,  # noqa: ANN001
) -> None:
    from test_resample import song, written

    from ptah import backup, resample

    lib, objects, (a, _b) = setup
    bucket = backup.DirBucket(tmp_path / "hf")
    pick = written(tmp_path / "새 녹음.mp3", song(180), 44100)
    copy = pick.read_bytes()
    edits.edit(
        lib, objects, [a], Change(), where=_where(tmp_path), new_mp3=pick, bucket=bucket
    )
    row = lib.song(a)
    assert row is not None
    path = tmp_path / "got.mp3"
    objects.download(row["mp3_key"], path)
    assert resample.sample_rate(path) == 48000 and mp3.label(path) == "머리말 없음"
    assert row["sound_sha256"] == mp3.sound(path)  # 맞춘 뒤의 소리로 셈했다
    assert not pick.exists()  # 저장, 백업, 대조 뒤에 고른 원본을 지웠다
    again = tmp_path / "또 고른 것.mp3"
    again.write_bytes(copy)  # 같은 44.1kHz 파일을 다시 고르면 맞춘 뒤 같은 소리다
    with pytest.raises(edits.EditProblem, match="소리가 같아요"):
        edits.edit(
            lib,
            objects,
            [a],
            Change(),
            where=_where(tmp_path),
            new_mp3=again,
            bucket=bucket,
        )
    assert again.read_bytes() == copy


def test_replace_mp3_is_one_song_at_a_time(setup, tmp_path: Path) -> None:  # noqa: ANN001
    from ptah import backup

    lib, objects, (a, b) = setup
    with pytest.raises(edits.EditProblem, match="한 곡씩"):
        edits.edit(
            lib,
            objects,
            [a, b],
            Change(),
            where=_where(tmp_path),
            new_mp3=_new_mp3(tmp_path),
            bucket=backup.DirBucket(tmp_path / "hf"),
        )


def test_forty_songs_artist_change_follows_tags_and_backup_and_undo(
    lib: Library, tmp_path: Path
) -> None:
    """지어낸 40곡: 가수를 한꺼번에 바꾸면 태그와 백업이 따르고 되돌리면 돌아온다."""
    from ptah import archive, backup

    objects = DirObjects(tmp_path / "objects")
    bucket = backup.DirBucket(tmp_path / "hf")
    src = tmp_path / "src"
    src.mkdir()
    ids = lib.add([made(objects, src, f"곡{i:02d}", "갑") for i in range(40)])
    archive.take(lib, objects, bucket)
    before = {r["track_id"]: r["mp3_key"] for r in lib.songs()}
    cs = edits.edit(lib, objects, ids, Change(artist="갑, 을"), where=_where(tmp_path))
    archive.take(lib, objects, bucket)
    rows = {r["track_id"]: r for r in lib.songs()}
    assert {r["artist"] for r in rows.values()} == {"갑, 을"}
    for t, r in rows.items():
        path = tmp_path / "check.mp3"
        objects.download(r["mp3_key"], path)
        tags = mp3.Tags(r["title"], "갑, 을", "앨범", "가사", JPEG, "image/jpeg")
        assert mp3.check(path, tags) == [], t
    saved = backup.read(bucket).tables["track"]
    assert {r["artist"] for r in saved} == {"갑, 을"} and len(saved) == 40
    edits.undo(lib, objects, cs, _where(tmp_path))
    archive.take(lib, objects, bucket)
    rows = {r["track_id"]: r for r in lib.songs()}
    assert {t: r["mp3_key"] for t, r in rows.items()} == before
    assert {r["artist"] for r in backup.read(bucket).tables["track"]} == {"갑"}
    assert set(objects.list()) == set(before.values())  # 새로 만든 40개는 치웠다
