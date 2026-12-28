"""앨범아트 메모리 한도, 묶어서 하는 백업, 하루 한 번 점검."""

import time
from pathlib import Path

from ptah import backup, context


def test_art_cache_has_a_cap() -> None:
    art = context.ArtCache(cap=250)
    loads: list[int] = []

    def load(i: int):  # noqa: ANN202
        return lambda: (loads.append(i), (bytes(100), "image/jpeg"))[1]

    for i in (1, 2, 3):
        art.get(i, load(i))
    assert art.size <= 250
    art.get(3, load(3))
    assert loads == [1, 2, 3]  # 3은 메모리에서
    art.get(1, load(1))
    assert loads == [1, 2, 3, 1]  # 1은 버려졌었다


def test_backups_are_batched() -> None:
    taken: list[float] = []
    b = context.Backups(lambda: taken.append(time.monotonic()) or "m", quiet=0.05)
    for _ in range(5):
        b.changed()
        time.sleep(0.01)
    time.sleep(0.2)
    assert len(taken) == 1  # 잇단 변경은 한 번에
    assert b.view()["pending"] is False and b.view()["warn"] is None


def test_backup_failure_is_shown() -> None:
    def fail() -> str:
        raise OSError("허깅페이스에 닿지 않음")

    b = context.Backups(fail, quiet=0.01)
    b.changed()
    time.sleep(0.1)
    assert b.view()["pending"] is True
    assert "백업하지 못했어요" in str(b.view()["warn"])
    b.stop()


def test_late_backup_is_shown() -> None:
    now = [0.0]
    b = context.Backups(lambda: "m", quiet=999, clock=lambda: now[0])
    b.changed()
    now[0] = context.BACKUP_LATE + 1
    assert b.view()["warn"] == "백업이 밀려 있어요"
    b.stop()


def test_daily_check(tmp_path: Path) -> None:
    bucket = backup.DirBucket(tmp_path / "hf")
    mark = tmp_path / "mark"
    problems = context.daily_check(bucket, mark, "2026-12-28")
    assert problems and "백업이 없어요" in problems[0]
    data = b"mp3"
    key = backup.sha256(data)
    backup.write(bucket, {"track": [{"mp3_key": key}]}, {key}, lambda _k: data)
    assert context.daily_check(bucket, mark, "2026-12-28") == []
    (tmp_path / "hf" / "files" / key).unlink()  # 허깅페이스에서 파일이 사라짐
    assert context.daily_check(bucket, mark, "2026-12-28") == []  # 오늘은 이미 봤다
    assert context.daily_check(bucket, mark, "2026-12-29")  # 다음 날 찾는다
