"""용량과 고아 객체(ADR-0014). 버킷은 가짜, DB는 흉내."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ptah import jobs, space
from ptah.library import Full

DAY = 24 * 3600
NOW = 10 * DAY


class Bucket:
    """크기와 만든 때만 있는 가짜 버킷."""

    def __init__(self, files: dict[str, tuple[int, float]]) -> None:
        self.files = dict(files)
        self.deleted: list[str] = []
        self.aborted = 0

    def list(self) -> dict[str, int]:
        return {k: s for k, (s, _) in self.files.items()}

    def list_times(self) -> dict[str, tuple[int, float]]:
        return dict(self.files)

    def delete(self, keys: list[str]) -> None:
        self.deleted += keys
        for k in keys:
            self.files.pop(k, None)

    def abort_uploads(self, older_than: float) -> int:
        self.aborted += 1
        return 0


class Db:
    def __init__(
        self, keys: set[str], songs: int | None = None, broken: bool = False
    ) -> None:
        self.keys, self.songs, self.broken = (
            keys,
            len(keys) if songs is None else songs,
            broken,
        )

    def mp3_keys(self) -> set[str]:
        if self.broken:
            raise OSError("DB에 닿지 않음")
        return set(self.keys)

    def track_count(self) -> int:
        if self.broken:
            raise OSError("DB에 닿지 않음")
        return self.songs


def tidy(db: Db, bucket: Bucket, jobs_dir: Path) -> space.Tidied:
    lib: Any = db
    objects: Any = bucket
    return space.tidy(lib, objects, jobs_dir, now=NOW)


def k(n: int) -> str:
    return f"{n:064x}"


def test_room_counts_the_real_listing_and_pending_uploads(tmp_path: Path) -> None:
    bucket = Bucket({k(1): (19_000_000_000, 0)})
    space.room(bucket, {k(2): 800_000_000}, tmp_path)  # type: ignore[arg-type]
    other = jobs.Work("수정-1", tmp_path).lock()  # 다른 일이 올리는 중
    other.save({"upload_bytes": {k(3): 200_000_000}})
    with pytest.raises(Full):
        space.room(bucket, {k(2): 800_000_000}, tmp_path)  # type: ignore[arg-type]
    other.release()


def test_room_does_not_count_a_name_twice(tmp_path: Path) -> None:
    bucket = Bucket({k(1): (19_800_000_000, 0)})
    # 이미 버킷에 있는 이름은 다시 올려도 늘지 않는다
    assert space.room(bucket, {k(1): 19_800_000_000}, tmp_path) == 19_800_000_000  # type: ignore[arg-type]
    with pytest.raises(Full):
        space.room(bucket, {k(2): 100_000_001}, tmp_path)  # type: ignore[arg-type]


def test_view_warns_from_the_listing(tmp_path: Path) -> None:
    got = space.view({k(1): 19_200_000_000}, tmp_path)
    assert got["bytes"] > got["warn"] and got["block"] == 19_900_000_000


def _files(n: int, old: bool = True) -> dict[str, tuple[int, float]]:
    return {k(i): (10, NOW - (2 * DAY if old else 3600)) for i in range(n)}


def test_old_orphans_are_deleted_but_young_and_recorded_ones_stay(
    tmp_path: Path,
) -> None:
    files = _files(30)
    files[k(100)] = (10, NOW - 3600)  # 아직 24시간이 안 됨
    files[k(101)] = (10, NOW - 2 * DAY)  # 진행 기록에 있다
    files[k(102)] = (10, NOW - 2 * DAY)  # 진짜 고아
    bucket = Bucket(files)
    rec = jobs.Work("추가-1", tmp_path)
    rec.save({"uploading": [k(101)]})
    done = tidy(Db({k(i) for i in range(30)}), bucket, tmp_path)  # type: ignore[arg-type]
    assert done.deleted == [k(102)] and done.alerts == []
    assert bucket.aborted == 1  # 덜 끝난 나눠 올리기도 본다


def test_no_delete_when_the_db_cannot_be_read(tmp_path: Path) -> None:
    bucket = Bucket(_files(5))
    done = tidy(Db(set(), broken=True), bucket, tmp_path)  # type: ignore[arg-type]
    assert bucket.deleted == [] and "DB를 읽지 못해" in done.alerts[0]


def test_no_delete_when_the_db_is_empty_but_the_bucket_is_not(tmp_path: Path) -> None:
    bucket = Bucket(_files(5))
    done = tidy(Db(set()), bucket, tmp_path)  # type: ignore[arg-type]
    assert bucket.deleted == [] and "DB에 곡이 없는데" in done.alerts[0]


def test_no_delete_above_ten_percent(tmp_path: Path) -> None:
    bucket = Bucket(_files(20))
    keep = {k(i) for i in range(17)}  # 3/20 = 15%
    done = tidy(Db(keep), bucket, tmp_path)  # type: ignore[arg-type]
    assert bucket.deleted == [] and "10%를 넘어" in done.alerts[0]
    keep = {k(i) for i in range(19)}  # 1/20 = 5%
    done = tidy(Db(keep), bucket, tmp_path)  # type: ignore[arg-type]
    assert bucket.deleted == [k(19)]


def test_mp3_in_db_but_missing_from_bucket_is_alerted(tmp_path: Path) -> None:
    bucket = Bucket(_files(10))
    done = tidy(Db({k(i) for i in range(10)} | {k(99)}), bucket, tmp_path)
    assert done.missing == [k(99)] and "보관함에 없는 mp3가 1개" in done.alerts[0]
