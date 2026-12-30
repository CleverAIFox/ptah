"""앱이 쓰는 보관함, mp3 저장소, 백업을 한곳에서 연다(ADR-0013).

- 열 때 DB가 멈춰 있으면 깨운다. 깨우는 동안 상태는 waking이고 진행을 보인다.
  인터넷이 없으면 offline이다. 화면은 빈 보관함이 아니라 연결 안 됨을 보인다.
- 앨범아트는 메모리에만 두고 크기에 한도를 둔다. 디스크에 두지 않는다.
- 수정, 삭제, 플레이리스트 바꾸기 뒤에는 백업을 한다. 잇달아 바꾸면 한 번에 묶는다.
  백업이 밀리거나 허깅페이스의 백업이 사라졌으면 화면에 알린다.
- 하루에 한 번 앱을 열 때 백업 목록이 온전한지, 목록이 가리키는 파일이 다 있는지 본다.
  데몬은 두지 않는다.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import archive, backup, edits, jobs, space
from .library import Library
from .objects import Objects

log = logging.getLogger("ptah.context")

ART_CAP = 96 * 1024 * 1024  # 앨범아트 메모리 한도(바이트)
BACKUP_QUIET = 20.0  # 마지막 변경 뒤 이만큼 조용하면 백업한다(초)
BACKUP_LATE = 10 * 60  # 이보다 오래 밀리면 알린다(초)


class ArtCache:
    """앨범아트를 메모리에만 둔다. 한도를 넘으면 오래 안 본 것부터 버린다."""

    def __init__(self, cap: int = ART_CAP) -> None:
        self.cap = cap
        self._items: OrderedDict[int, tuple[bytes, str]] = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()

    def get(self, album_id: int, load: Callable[[], tuple[bytes, str] | None]) -> Any:
        """있으면 주고 없으면 읽어 둔다."""
        with self._lock:
            if album_id in self._items:
                self._items.move_to_end(album_id)
                return self._items[album_id]
        found = load()
        if found is None:
            return None
        with self._lock:
            if album_id not in self._items:
                self._items[album_id] = found
                self._size += len(found[0])
                while self._size > self.cap and len(self._items) > 1:
                    _, (data, _) = self._items.popitem(last=False)
                    self._size -= len(data)
        return found

    def forget(self) -> None:
        """앨범아트가 바뀌었을 수 있다. 다 버린다."""
        with self._lock:
            self._items.clear()
            self._size = 0

    @property
    def size(self) -> int:
        """지금 쓰는 바이트."""
        return self._size


@dataclass
class BackupState:
    """화면에 보일 백업 상태."""

    dirty_since: float | None = None
    last_ok: str | None = None
    error: str | None = None
    problems: list[str] = field(default_factory=list)  # 하루 점검에서 찾은 것


class Backups:
    """변경 뒤에 백업한다. 잇달아 바뀌면 조용해질 때 한 번만 한다."""

    def __init__(
        self,
        take: Callable[[], str],
        quiet: float = BACKUP_QUIET,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._take = take
        self.quiet = quiet
        self._clock = clock
        self.state = BackupState()
        self._changed_at = 0.0
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None

    def changed(self) -> None:
        """보관함이 바뀌었다. 조용해지면 백업한다."""
        with self._lock:
            now = self._clock()
            self._changed_at = now
            if self.state.dirty_since is None:
                self.state.dirty_since = now
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.quiet, self.run)
            self._timer.daemon = True
            self._timer.start()

    def run(self) -> bool:
        """지금 백업한다. 되면 참."""
        with self._lock:
            started = self._changed_at
        try:
            self._take()
        except Exception as e:
            log.warning("백업 실패: %s", e)
            self.state.error = "백업하지 못했어요. 잠시 뒤 다시 해요"
            with self._lock:  # 1분 뒤 다시 한다
                self._timer = threading.Timer(60, self.run)
                self._timer.daemon = True
                self._timer.start()
            return False
        with self._lock:
            self.state.error = None
            self.state.last_ok = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            if self._changed_at == started:  # 그사이 또 바뀌지 않았다
                self.state.dirty_since = None
        return True

    def late(self) -> bool:
        """백업이 오래 밀렸다."""
        since = self.state.dirty_since
        return since is not None and self._clock() - since > BACKUP_LATE

    def view(self) -> dict[str, object]:
        """화면에 주는 모양."""
        s = self.state
        warn = s.error or ("백업이 밀려 있어요" if self.late() else None)
        if s.problems:
            warn = "허깅페이스의 백업이 온전하지 않아요: " + s.problems[0]
        return {"pending": s.dirty_since is not None, "last": s.last_ok, "warn": warn}

    def stop(self) -> None:
        """앱이 꺼질 때. 밀린 백업이 있으면 지금 한다."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
        if self.state.dirty_since is not None:
            self.run()


def daily_check(
    bucket: backup.Bucket, mark: Path, today: str | None = None
) -> list[str]:
    """하루에 한 번만 백업을 점검한다. 오늘 이미 했으면 빈 목록."""
    day = today or datetime.now(UTC).strftime("%Y-%m-%d")
    try:
        if mark.read_text().strip() == day:
            return []
    except OSError:
        pass
    try:
        backup.read(bucket)  # 가장 새 목록과 표의 지문
        problems = backup.check(bucket)
    except backup.BackupError as e:
        problems = [str(e)]
    if not problems:
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(day)
    return problems


class Context:
    """열린 보관함. 서버가 하나를 들고 쓴다."""

    def __init__(
        self,
        lib: Library,
        objects: Objects,
        bucket: backup.Bucket,
        quiet: float = BACKUP_QUIET,
        where: edits.Where | None = None,
    ) -> None:
        self.lib = lib
        self.objects = objects
        self.bucket = bucket
        self.where = where or edits.Where()
        self.art = ArtCache()
        self.backups = Backups(self._back_up, quiet)
        self.alerts: list[str] = []  # 고아 정리가 지우지 않고 알린 것
        self._listing: dict[str, int] | None = None  # 버킷 목록(바뀌면 다시 읽는다)
        self.generation = 0  # 보관함이 바뀔 때마다 는다(노래 추가 표가 다시 읽는다)
        self._listing_lock = threading.Lock()

    def usage(self) -> dict[str, int]:
        """쓰는 양. 버킷의 실제 목록으로 센다. 목록은 바뀐 뒤에만 다시 읽는다."""
        with self._listing_lock:
            if self._listing is None:
                self._listing = self.objects.list()
            listing = self._listing
        return space.view(listing, self.where.jobs_dir)

    def _back_up(self) -> str:
        """백업하고, 그 전에 저장을 마친 일의 기록을 지운다."""
        started = time.time()
        name = archive.take(self.lib, self.objects, self.bucket)
        edits.finish_saved(started, self.where)
        return name

    def changed(self, art: bool = False) -> None:
        """보관함이 바뀌었다."""
        self.generation += 1
        if art:
            self.art.forget()
        with self._listing_lock:
            self._listing = None
        self.backups.changed()

    def on_open(self, where: edits.Where | None = None) -> None:
        """앱을 열 때 한 번.

        덜 끝난 수정·삭제·되돌리기를 끝내고, 기록 없는 작업 폴더를 치우고,
        7일이 지난 것과 고아 객체를 치우고, 하루 한 번 백업을 본다.
        """
        if where is not None:
            self.where = where
        try:
            jobs.sweep(self.where.jobs_dir, self.where.work_dir)
            if edits.recover(self.lib, self.objects, self.where, self.bucket):
                self.changed(art=True)  # 백업만 남은 일이 있다
        except Exception as e:  # noqa: BLE001 - 열기를 막지 않는다
            log.warning("덜 끝난 일을 잇지 못함: %s", e)
        try:
            if edits.purge(self.lib, self.objects):
                self.changed()
        except Exception as e:  # noqa: BLE001 - 열기를 막지 않는다
            log.warning("정리 실패: %s", e)
        try:
            done = space.tidy(self.lib, self.objects, self.where.jobs_dir)
            self.alerts = done.alerts
            if done.deleted or done.aborted:
                with self._listing_lock:
                    self._listing = None
        except Exception as e:  # noqa: BLE001 - 열기를 막지 않는다
            log.warning("고아 정리 실패: %s", e)
        try:
            self.backups.state.problems = daily_check(
                self.bucket, jobs.STATE / "backup-checked"
            )
        except Exception as e:  # noqa: BLE001
            log.warning("백업 점검 실패: %s", e)
