"""이미 있는 곡의 완성본을 지금 규칙으로 한 번 다시 만들기(ADR-0014 인코더 표시)."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import oracledb
import pytest

from ptah import archive, backup, edits, finish, jobs, mp3, renew, resample
from ptah.ingest import mp3_seconds
from ptah.library import Library, Mp3, NewSong
from ptah.objects import DirObjects, sha256_file

from .test_library import JPEG, lib  # noqa: F401 - 픽스처

__all__ = ["lib"]


def encoded(path: Path, how: str, hz: int = 48000) -> Path:
    """지어낸 소리(사인파 31초). how: lavc(FFmpeg 192k), lame(LAME 320k)."""
    if not (shutil.which("ffmpeg") and shutil.which("lame")):
        pytest.fail("ffmpeg와 lame이 필요하다(CI는 설치한다)")
    sine = f"sine=frequency=330:duration=31:sample_rate={hz}"
    run = lambda *a: subprocess.run(a, check=True, capture_output=True)  # noqa: E731
    if how == "lame":
        wav = path.with_suffix(".wav")
        run("ffmpeg", "-y", "-f", "lavfi", "-i", sine, "-ac", "2", str(wav))
        run("lame", "--silent", "-b", "320", str(wav), str(path))
        wav.unlink()
    else:
        run(
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            sine,
            "-ac",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            str(path),
        )
    return path


def old_song(
    objects: DirObjects,
    folder: Path,
    title: str,
    how: str,
    hz: int = 48000,
    longer_ms: int = 0,
) -> NewSong:
    """1.0.0-rc.3까지의 완성본: 이름표를 그대로 두고, 지문은 옛 셈, 태그 지문은 1판."""
    folder.mkdir(parents=True, exist_ok=True)
    out = encoded(folder / f"{title}.mp3", how, hz)
    tags = mp3.Tags(title, "갑", "앨범", "가사", JPEG, "image/jpeg")
    mp3._write(out, tags)  # 옛 make: 태그만 새로 쓴다
    key = sha256_file(out)
    size = objects.put(key, out)
    ms = round(mp3_seconds(out) * 1000)
    version = finish.MP3_VERSION
    finish.MP3_VERSION = 1
    try:
        old_tags = finish.fingerprint(tags, hashlib.sha256(JPEG).hexdigest())
    finally:
        finish.MP3_VERSION = version
    m = Mp3(key, size, ms, old_tags, mp3.sound(out, label_zeroed=False))
    out.unlink()
    listed = ms - longer_ms  # 적은 길이. mp3가 이만큼 길다
    return NewSong(
        title, "갑", "앨범", JPEG, "image/jpeg", listed, "애플", "가사", "가사", "판", m
    )


def _count(owner: oracledb.Connection, table: str) -> int:
    cur = owner.cursor()
    cur.execute(f"SELECT COUNT(*) FROM {table}")
    (n,) = cur.fetchone()
    return int(n)


def test_renew_unifies_old_songs_and_deletes_old_files_by_list(
    lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    from .test_edits import made

    objects = DirObjects(tmp_path / "objects")
    bucket = backup.DirBucket(tmp_path / "hf")
    where = edits.Where(tmp_path / "j", tmp_path / "w", lambda _s: None)
    src = tmp_path / "src"
    ids = lib.add(
        [
            old_song(objects, src, "가", "lavc"),
            old_song(objects, src, "나", "lavc"),
            old_song(objects, src, "다", "lame"),
            made(objects, tmp_path, "라", "갑"),  # 이미 지금 규칙
            old_song(objects, src, "마", "lame", 44100),  # 48kHz로 맞출 곡
        ]
    )
    lib.verify(ids[:2])
    archive.take(lib, objects, bucket)
    before = {r["track_id"]: r for r in lib.songs()}
    sets = _count(oracle_owner, "change_set")
    # 다른 일(되돌리기)이 아직 가리키는 옛 완성본은 지우지 않는다
    other = jobs.Work(jobs.new_id("되돌리기"), where.jobs_dir, where.work_dir)
    other.save(
        {
            "kind": "되돌리기",
            "step": "지우기",
            "candidates": [before[ids[2]]["mp3_key"]],
        }
    )

    got = renew.run(lib, objects, bucket, where)

    assert (got.made, got.same, got.resampled) == (4, 1, 1)
    assert got.labels == {"바꿀 것": 4}  # 받은 mp3의 이름표 상태
    assert got.low == {"192kbps예요": 2}  # 320kbps가 아닌 곡
    assert got.deleted == 3 and got.kept == [before[ids[2]]["mp3_key"]]
    rows = {r["track_id"]: r for r in lib.songs()}
    saved = {r["track_id"]: r for r in backup.read(bucket).tables["track"]}
    for t in ids[:3]:
        old, new = before[t], rows[t]
        assert new["mp3_key"] != old["mp3_key"]
        assert old["mp3_key"] not in objects.list() or t == ids[2]
        path = tmp_path / "check.mp3"
        objects.download(new["mp3_key"], path)
        assert mp3.label(path) == "통일됨" and new["sound_sha256"] == mp3.sound(path)
        assert saved[t]["sound_sha256"] == new["sound_sha256"]  # 백업까지 했다
    assert rows[ids[3]]["mp3_key"] == before[ids[3]]["mp3_key"]  # 손대지 않음
    # 44.1kHz였던 곡: 48kHz로 맞췄고 머리말이 없으며, 지문은 맞춘 소리로 새로 셈했다
    path = tmp_path / "check.mp3"
    objects.download(rows[ids[4]]["mp3_key"], path)
    assert resample.sample_rate(path) == 48000 and mp3.label(path) == "머리말 없음"
    assert rows[ids[4]]["sound_sha256"] == mp3.sound(path)
    assert rows[ids[4]]["sound_sha256"] != before[ids[4]]["sound_sha256"]
    assert before[ids[4]]["mp3_key"] not in objects.list()
    assert [rows[t]["verified"] for t in ids] == [1, 1, 0, 0, 0]  # 도장은 그대로
    assert _count(oracle_owner, "change_set") == sets  # 되돌리기 목록에 없다
    assert jobs.unfinished(renew.KIND, where.jobs_dir) == []
    again = renew.run(lib, objects, bucket, where)
    assert (again.made, again.same) == (0, 5)


def test_renew_stops_when_the_file_does_not_match_the_db(
    lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    objects = DirObjects(tmp_path / "objects")
    bucket = backup.DirBucket(tmp_path / "hf")
    where = edits.Where(tmp_path / "j", tmp_path / "w", lambda _s: None)
    (t,) = lib.add([old_song(objects, tmp_path / "src", "가", "lavc")])
    row = lib.song(t)
    assert row is not None
    cur = oracle_owner.cursor()  # DB의 지문이 파일과 다르다
    cur.execute(
        "UPDATE track SET sound_sha256 = RPAD('0', 64, '0') WHERE track_id = :t", t=t
    )
    oracle_owner.commit()
    with pytest.raises(renew.RenewProblem, match="DB의 지문과 달라요"):
        renew.run(lib, objects, bucket, where)
    assert lib.song(t)["mp3_key"] == row["mp3_key"]  # type: ignore[index]


def test_renew_holds_a_song_that_would_break_the_length_rule(
    lib: Library, tmp_path: Path
) -> None:
    objects = DirObjects(tmp_path / "objects")
    bucket = backup.DirBucket(tmp_path / "hf")
    where = edits.Where(tmp_path / "j", tmp_path / "w", lambda _s: None)
    src = tmp_path / "src"
    ids = lib.add(
        [
            old_song(objects, src, "가", "lame", 44100, longer_ms=990),  # 맞추면 넘는다
            old_song(objects, src, "나", "lame", 44100),
        ]
    )
    before = {r["track_id"]: r for r in lib.songs()}

    got = renew.run(lib, objects, bucket, where)

    assert (got.made, got.resampled, got.held) == (1, 1, 1)
    rows = {r["track_id"]: r for r in lib.songs()}
    assert rows[ids[0]]["mp3_key"] == before[ids[0]]["mp3_key"]  # 보류: 그대로
    assert before[ids[0]]["mp3_key"] in objects.list()
    assert rows[ids[1]]["mp3_key"] != before[ids[1]]["mp3_key"]
    assert jobs.unfinished(renew.KIND, where.jobs_dir) == []
