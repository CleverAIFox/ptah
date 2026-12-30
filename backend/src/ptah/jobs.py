"""일의 진행 기록과 중간 파일(ADR-0014).

- 진행 기록(작음)은 ``~/Library/Application Support/Ptah/jobs/<일>.json``에 둔다.
  날아가지 않는 곳이다. 일이 끝나면 지운다.
- 중간 파일은 ``~/Library/Caches/Ptah/work/<일>/``에 둔다.
  날아가면 원본으로 다시 만든다.
- 기록은 본인만 읽게(0600) 임시 이름으로 쓰고, 디스크에 내려간 것을 확인
  (``F_FULLFSYNC``)한 뒤 이름을 바꾼다. 부르는 쪽은 그 뒤에 다음 단계를 한다.
- 일마다 잠금 파일(``jobs/<일>.lock``)에 ``flock``을 건다. 앱이 죽으면 잠금은 저절로
  풀린다. 잠긴 일은 이어 하지도 치우지도 않는다. 잠금 파일은 작업 폴더가 비워져도
  남도록 기록 옆에 둔다.
- 기록이 없는 작업 폴더는 앱을 켤 때 지운다(``sweep``).
- 다시 시도(``retry``)는 횟수에 끝을 두고, 간격을 늘리며 흩뜨린다.
  규칙 위반은 다시 하지 않는다.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import logging
import os
import random
import shutil
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("ptah.jobs")

STATE = Path(
    os.environ.get("PTAH_STATE")
    or Path.home() / "Library" / "Application Support" / "Ptah"
)
JOBS = STATE / "jobs"
PLUG_IN = "SSD를 연결하고 계속을 눌러 주세요"


def unplugged(path: Path) -> bool:
    """`path`가 빠진 외장 디스크(`/Volumes/<이름>`) 위에 있다.

    파일이 없을 때, 지운 것인지 디스크가 빠진 것인지 가린다. 디스크가 빠졌으면 일을
    끝내지 않고 기록을 둔다. 시험은 PTAH_VOLUMES로 자리를 바꾼다.
    """
    root = Path(os.environ.get("PTAH_VOLUMES", "/Volumes"))
    try:
        rest = Path(path).relative_to(root)
    except ValueError:
        return False
    return bool(rest.parts) and not (root / rest.parts[0]).exists()


WORK = Path(
    os.environ.get("PTAH_WORK") or Path.home() / "Library" / "Caches" / "Ptah" / "work"
)


def _dirs(jobs: Path | None, work: Path | None) -> tuple[Path, Path]:
    """빈 자리는 지금의 기본 자리로(시험이 모듈 값을 바꿀 수 있게 부를 때 읽는다)."""
    return jobs or JOBS, work or WORK


class Busy(Exception):
    """다른 프로세스가 이 일을 하고 있다."""


def _sync(fd: int) -> None:
    """디스크까지 내린다. 맥의 fsync는 드라이브 캐시를 비우지 않는다(F_FULLFSYNC)."""
    full = getattr(fcntl, "F_FULLFSYNC", None)
    if full is not None:
        try:
            fcntl.fcntl(fd, full)
            return
        except OSError:
            pass  # 지원하지 않는 파일 시스템
    os.fsync(fd)


def write_durable(path: Path, data: bytes) -> None:
    """임시 이름으로 쓰고 디스크에 내린 뒤 이름을 바꾼다. 본인만 읽는다."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    part = path.with_name(f".{path.name}.{os.getpid()}.part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
        _sync(fd)
    finally:
        os.close(fd)
    os.replace(part, path)
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        _sync(folder)  # 이름 바꾸기도 내린다
    finally:
        os.close(folder)


def new_id(kind: str) -> str:
    """일 이름. 곡 이름은 쓰지 않는다."""
    return f"{kind}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}"


class Work:
    """일 하나. 진행 기록, 잠금, 작업 폴더를 함께 든다."""

    def __init__(
        self, id: str, jobs: Path | None = None, work: Path | None = None
    ) -> None:
        jobs, work = _dirs(jobs, work)
        self.id = id
        self.record = jobs / f"{id}.json"
        self._lock_path = jobs / f"{id}.lock"
        self._work = work / id
        self._fd: int | None = None

    # ── 잠금
    def lock(self) -> Work:
        """잠근다. 다른 프로세스가 잠갔으면 Busy."""
        self._lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self._lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            os.close(fd)
            if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                raise Busy(self.id) from e
            raise
        self._fd = fd
        return self

    def release(self) -> None:
        """잠금을 푼다. 기록은 남는다."""
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    # ── 기록
    def save(self, data: dict[str, Any]) -> None:
        """진행을 적는다. 돌아오면 디스크에 있다."""
        write_durable(
            self.record, json.dumps(data, ensure_ascii=False, indent=1).encode()
        )

    def load(self) -> dict[str, Any]:
        """적힌 진행."""
        return json.loads(self.record.read_text())

    @property
    def side(self) -> Path:
        """기록 옆의 작은 파일 자리(예: 수정에 쓸 앨범아트). 날아가지 않는 곳이다."""
        return self.record.with_suffix(".bin")

    # ── 중간 파일
    @property
    def folder(self) -> Path:
        """작업 폴더. 비워져 있으면 다시 만든다."""
        self._work.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self._work

    def drop_files(self) -> None:
        """중간 파일만 지운다(저장을 마친 뒤)."""
        shutil.rmtree(self._work, ignore_errors=True)

    def finish(self) -> None:
        """일이 끝났다. 기록, 작업 폴더, 잠금 파일을 지운다."""
        self.drop_files()
        self.side.unlink(missing_ok=True)
        self.record.unlink(missing_ok=True)
        self._lock_path.unlink(missing_ok=True)
        self.release()


def locked(id: str, jobs: Path | None = None) -> bool:
    """누가 이 일을 잠그고 있다."""
    try:
        Work(id, jobs).lock().release()
    except Busy:
        return True
    return False


def records(jobs: Path | None = None) -> list[str]:
    """기록이 있는 일 전부(잠긴 것도). 오래된 것부터."""
    jobs, _ = _dirs(jobs, None)
    if not jobs.is_dir():
        return []
    return sorted(p.stem for p in jobs.glob("*.json") if not p.name.startswith("."))


def unfinished(kind: str | None = None, jobs: Path | None = None) -> list[str]:
    """기록이 남고 아무도 잠그지 않은 일. 오래된 것부터."""
    ids = records(jobs)
    return [
        i
        for i in ids
        if (kind is None or i.startswith(f"{kind}-")) and not locked(i, jobs)
    ]


def sweep(jobs: Path | None = None, work: Path | None = None) -> list[str]:
    """기록이 없고 잠기지 않은 작업 폴더와 반쯤 쓴 기록을 지운다. 지운 이름."""
    jobs, work = _dirs(jobs, work)
    gone: list[str] = []
    if work.is_dir():
        for folder in sorted(work.iterdir()):
            if (jobs / f"{folder.name}.json").exists() or locked(folder.name, jobs):
                continue
            if folder.is_dir():
                shutil.rmtree(folder, ignore_errors=True)
            else:
                folder.unlink(missing_ok=True)
            gone.append(folder.name)
    if jobs.is_dir():
        for part in jobs.glob(".*.part"):
            part.unlink(missing_ok=True)
        for lock in jobs.glob("*.lock"):
            if not (jobs / f"{lock.stem}.json").exists() and not locked(
                lock.stem, jobs
            ):
                lock.unlink(missing_ok=True)
    return gone


@contextlib.contextmanager
def scratch(
    kind: str, work: Path | None = None, jobs: Path | None = None
) -> Iterator[Path]:
    """기록 없이 잠깐 쓰는 작업 폴더. 잠근 채 쓰고 끝나면 지운다."""
    w = Work(new_id(kind), jobs, work).lock()
    try:
        yield w.folder
    finally:
        w.finish()


def retry[T](
    act: Callable[[], T],
    *,
    attempts: int = 4,
    base: float = 1.0,
    cap: float = 30.0,
    final: tuple[type[BaseException], ...] = (),
    sleep: Callable[[float], None] = time.sleep,
    what: str = "",
) -> T:
    """실패하면 다시 한다. 간격은 늘리며 흩뜨린다(0~min(cap, base·2^n)).

    `final`에 든 예외(규칙 위반 등)는 다시 하지 않고 바로 던진다.
    """
    for n in range(attempts):
        try:
            return act()
        except final:
            raise
        except Exception as e:
            if n == attempts - 1:
                raise
            wait = random.uniform(0, min(cap, base * 2**n))
            log.warning(
                "%s 실패(%d/%d), %.1f초 뒤 다시: %s", what, n + 1, attempts, wait, e
            )
            sleep(wait)
    raise AssertionError
