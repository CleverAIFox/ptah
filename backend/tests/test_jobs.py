"""진행 기록과 작업 폴더(ADR-0014)."""

from __future__ import annotations

import stat
import subprocess
import sys
from pathlib import Path

import pytest

from ptah import jobs


def test_record_is_owner_only_and_left_whole(tmp_path: Path) -> None:
    w = jobs.Work("추가-1", tmp_path / "j", tmp_path / "w").lock()
    w.save({"step": 1, "이름": "가"})
    assert stat.S_IMODE(w.record.stat().st_mode) == 0o600
    assert w.load() == {"step": 1, "이름": "가"}
    assert [p.name for p in w.record.parent.iterdir() if p.suffix == ".part"] == []
    w.release()


def test_lock_refuses_a_second_holder_and_frees_when_the_process_dies(
    tmp_path: Path,
) -> None:
    jobs_dir = tmp_path / "j"
    w = jobs.Work("수정-1", jobs_dir, tmp_path / "w").lock()
    code = (
        "import sys; from pathlib import Path; from ptah import jobs\n"
        f"try: jobs.Work('수정-1', Path({str(jobs_dir)!r})).lock()\n"
        "except jobs.Busy: sys.exit(3)\n"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 3
    w.release()
    holder = subprocess.Popen(  # 잠근 채 죽는다
        [
            sys.executable,
            "-c",
            "import os; from pathlib import Path; from ptah import jobs\n"
            f"jobs.Work('삭제-1', Path({str(jobs_dir)!r})).lock(); os._exit(9)",
        ]
    )
    assert holder.wait() == 9
    jobs.Work("삭제-1", jobs_dir).lock().release()  # 죽으면 잠금이 풀린다


def test_sweep_keeps_recorded_and_locked_work(tmp_path: Path) -> None:
    j, w = tmp_path / "j", tmp_path / "w"
    kept = jobs.Work("추가-1", j, w).lock()
    kept.save({"step": 4})
    kept.folder.joinpath("a.mp3").write_bytes(b"x")
    busy = jobs.Work("수정-2", j, w).lock()  # 기록 전, 지금 쓰는 중
    busy.folder.joinpath("b.mp3").write_bytes(b"y")
    (w / "추가-0").mkdir()  # 기록 없는 찌꺼기
    (w / "추가-0" / "c.mp3").write_bytes(b"z")
    gone = jobs.sweep(j, w)
    assert "추가-0" in gone and not (w / "추가-0").exists()
    assert (w / "추가-1" / "a.mp3").exists() and (w / "수정-2" / "b.mp3").exists()
    kept.release()
    busy.release()


def test_finish_leaves_no_trace(tmp_path: Path) -> None:
    w = jobs.Work("추가-1", tmp_path / "j", tmp_path / "w").lock()
    w.save({"step": 7})
    w.folder.joinpath("a").write_bytes(b"x")
    w.finish()
    w.release()
    assert list((tmp_path / "j").iterdir()) == []
    assert not (tmp_path / "w").exists() or list((tmp_path / "w").iterdir()) == []


def test_scratch_is_owner_only_and_removed(tmp_path: Path) -> None:
    with jobs.scratch("지갑", tmp_path / "w", tmp_path / "j") as folder:
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
        (folder / "ewallet.pem").write_bytes(b"x")
    assert not folder.exists()


def test_retry_is_bounded_growing_and_skips_rule_violations() -> None:
    waits: list[float] = []
    calls = {"n": 0}

    def flaky() -> str:
        calls["n"] += 1
        raise OSError("끊김")

    with pytest.raises(OSError):
        jobs.retry(flaky, attempts=4, base=1.0, cap=30.0, sleep=waits.append)
    assert calls["n"] == 4 and len(waits) == 3  # 끝이 있다
    assert all(0 <= w <= lim for w, lim in zip(waits, (1, 2, 4), strict=True))

    calls["n"] = 0

    def wrong() -> str:
        calls["n"] += 1
        raise ValueError("규칙 위반")

    with pytest.raises(ValueError):
        jobs.retry(wrong, final=(ValueError,), sleep=waits.append)
    assert calls["n"] == 1  # 규칙 위반은 다시 하지 않는다
