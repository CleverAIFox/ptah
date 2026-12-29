"""백업의 모양과 되살리기.

한 번만 올리기, manifest는 맨 마지막, 30개 남기기, 가리키지 않는 파일만 지우기.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ptah import backup


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


ART = b"\xff\xd8\xff" + b"art" * 10
MP3 = b"ID3" + b"sound" * 10
TABLES = {
    "album": [{"album_id": 1, "title": "첫차", "art_sha256": sha(ART)}],
    "track": [
        {
            "track_id": 1,
            "title": "새벽 버스",
            "lyrics": None,
            "verified_at": datetime(2026, 12, 28, 1, 2, 3, 456789, tzinfo=UTC),
            "mp3_key": sha(MP3),
        }
    ],
}
FILES = {sha(ART): ART, sha(MP3): MP3}


class Recorder(backup.DirBucket):
    """올린 순서를 적는 시험용 버킷."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.puts: list[str] = []
        self.fetched: list[str] = []

    def put(self, items: list[tuple[bytes, str]]) -> None:
        self.puts += [path for _, path in items]
        super().put(items)


def make(bucket: backup.Bucket, at: str = "20261228T010203Z", **kw: object) -> str:
    fetched: list[str] = []

    def fetch(key: str) -> bytes:
        fetched.append(key)
        return FILES[key]

    name = backup.write(bucket, TABLES, set(FILES), fetch, stamp=at, **kw)  # type: ignore[arg-type]
    if isinstance(bucket, Recorder):
        bucket.fetched += fetched
    return name


def test_shape_and_manifest_last(tmp_path: Path) -> None:
    b = Recorder(tmp_path)
    name = make(b)
    assert name == "manifests/20261228T010203Z.json"
    assert b.puts[-1] == name  # manifest는 맨 마지막
    files = set(b.list("files/"))
    assert files == {f"files/{k}" for k in FILES}  # 이름은 sha256, 곡명이 없다
    m = json.loads(b.get(name))
    assert m["format"] == 1
    assert m["files"] == {k: len(v) for k, v in FILES.items()}
    track = m["tables"]["track"]
    assert track["rows"] == 1
    assert track["path"] == "tables/20261228T010203Z/track.jsonl"
    assert track["sha256"] == sha(b.get(track["path"]))
    line = json.loads(b.get(track["path"]).decode().strip())
    assert line["verified_at"] == "2026-12-28T01:02:03.456789Z"
    assert line["lyrics"] is None


def test_same_file_once(tmp_path: Path) -> None:
    b = Recorder(tmp_path)
    make(b, "20261228T010203Z")
    first = len(b.fetched)
    make(b, "20261228T010204Z")
    assert first == 2
    assert len(b.fetched) == 2  # 이미 있는 파일은 다시 받지도 올리지도 않는다


def test_wrong_file_refused(tmp_path: Path) -> None:
    b = backup.DirBucket(tmp_path)
    with pytest.raises(backup.BackupError, match="지문"):
        backup.write(
            b, TABLES, set(FILES), lambda k: b"other", stamp="20261228T010203Z"
        )
    assert b.list("manifests/") == {}  # 깨진 백업은 manifest를 남기지 않는다


def test_keep_30_and_only_unreferenced_files_go(tmp_path: Path) -> None:
    b = backup.DirBucket(tmp_path)
    old = {"x" * 64: b"old"}
    backup.write(
        b, {"t": []}, {sha(b"old")}, lambda k: b"old", stamp="20261201T000000Z"
    )
    for i in range(31):
        make(b, f"20261228T0100{i:02d}Z")
    names = sorted(b.list("manifests/"))
    assert len(names) == 30
    assert names[0] == "manifests/20261228T010001Z.json"
    assert f"files/{sha(b'old')}" not in b.list(
        "files/"
    )  # 어느 manifest도 가리키지 않음
    assert set(b.list("files/")) == {f"files/{k}" for k in FILES}
    assert not [p for p in b.list("tables/") if "20261201" in p or "T010000Z" in p]
    del old


class LateList(backup.DirBucket):
    """올린 manifest가 목록에 한 박자 늦게 보이는 버킷(허깅페이스에서 본 일)."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.hidden: set[str] = set()

    def put(self, items: list[tuple[bytes, str]]) -> None:
        super().put(items)
        self.hidden |= {p for _, p in items if p.startswith("manifests/")}

    def list(self, prefix: str) -> dict[str, int]:
        got = super().list(prefix)
        return {p: n for p, n in got.items() if p not in self.hidden}


def test_fresh_backup_survives_a_late_listing(tmp_path: Path) -> None:
    b = LateList(tmp_path)
    make(b, "20261228T010000Z")
    b.hidden.clear()  # 앞의 것은 이제 보인다
    name = make(b, "20261228T010001Z", keep=1)
    b.hidden.clear()
    assert backup.check(b) == []  # 방금 올린 백업이 온전하다
    assert backup.read(b, name).tables["track"][0]["track_id"] == 1
    assert sorted(b.list("manifests/")) == [name]  # keep=1: 앞의 것만 지웠다


def test_earlier_backups_of_this_app_survive_a_late_listing(tmp_path: Path) -> None:
    b = LateList(tmp_path)  # 이 앱이 올린 manifest가 하나도 목록에 보이지 않는다
    names = [make(b, f"20261228T0100{i:02d}Z", keep=2) for i in range(3)]
    b.hidden.clear()
    assert backup.check(b) == []
    assert sorted(b.list("manifests/")) == names[1:]  # keep=2


def test_backups_in_one_app_take_turns(tmp_path: Path) -> None:
    import threading

    b = backup.DirBucket(tmp_path)
    order: list[str] = []
    first_in = threading.Event()
    go_on = threading.Event()

    def slow(key: str) -> bytes:
        order.append("가 시작")
        first_in.set()
        go_on.wait(5)
        order.append("가 끝")
        return FILES[key]

    a = threading.Thread(
        target=lambda: backup.write(
            b, TABLES, {sha(MP3)}, slow, stamp="20261228T010000Z"
        )
    )
    a.start()
    first_in.wait(5)
    c = threading.Thread(
        target=lambda: (
            order.append("나 부름"),
            make(b, "20261228T010001Z"),
            order.append("나 끝"),
        )
    )
    c.start()
    c.join(0.3)
    assert c.is_alive()  # 가가 끝날 때까지 기다린다
    go_on.set()
    a.join(5)
    c.join(5)
    assert order == ["가 시작", "나 부름", "가 끝", "나 끝"]
    assert backup.check(b) == []


def test_read_back(tmp_path: Path) -> None:
    b = backup.DirBucket(tmp_path)
    make(b)
    got = backup.read(b)
    assert got.tables["album"] == [
        {"album_id": 1, "title": "첫차", "art_sha256": sha(ART)}
    ]
    assert got.tables["track"][0]["verified_at"] == "2026-12-28T01:02:03.456789Z"
    assert got.file(sha(MP3)) == MP3


def test_check_finds_missing_and_broken(tmp_path: Path) -> None:
    b = backup.DirBucket(tmp_path)
    make(b)
    assert backup.check(b) == []
    (tmp_path / "files" / sha(MP3)).write_bytes(b"broken")
    (tmp_path / "files" / sha(ART)).unlink()
    problems = backup.check(b)
    assert any("없음" in p for p in problems)
    assert any("크기" in p for p in problems)


def test_no_backup(tmp_path: Path) -> None:
    with pytest.raises(backup.BackupError, match="백업이 없"):
        backup.read(backup.DirBucket(tmp_path))
