"""곡을 바꾸는 일은 명령줄과 화면 서버를 통틀어 이 맥에서 한 번에 하나만 돈다.

원본은 Cloudflare에 있고, 이 맥에는 차례 잠금 파일만 둔다(ADR-0011).
"""

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

STATE = Path.home() / "Library" / "Application Support" / "Ptah"


class Busy(Exception):
    """다른 곳에서 곡을 바꾸는 일이 돌고 있다."""


def state() -> Path:
    """앱이 이 맥에 두는 것(잠금 파일)의 폴더.

    시험은 `PTAH_STATE`로 임시 폴더를 준다.
    """
    return Path(os.environ.get("PTAH_STATE") or STATE)


class Turn:
    """잡은 차례. close로 놓는다. 프로세스가 죽으면 맥이 파일 잠금을 푼다."""

    def __init__(self, fd: int) -> None:
        self._fd: int | None = fd

    def close(self) -> None:
        """차례를 놓는다. 두 번 불러도 된다."""
        if self._fd is not None:
            os.close(self._fd)  # 닫으면 flock이 풀린다
            self._fd = None


def take_turn(what: str) -> Turn:
    """곡을 바꾸는 일의 차례를 잡는다. 이미 누가 잡았으면 Busy.

    잠금 파일에 flock을 건다. 같은 프로세스 안에서도 다시 열면 막힌다.
    """
    lock = state() / "ptah.turn"
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        holder = os.pread(fd, 200, 0).decode(errors="replace").strip() or "다른 작업"
        os.close(fd)
        raise Busy(f"{holder}이 아직 돌고 있어요. 끝난 뒤 다시 해 주세요") from None
    os.ftruncate(fd, 0)
    os.pwrite(fd, what.encode(), 0)
    return Turn(fd)


@contextmanager
def one_at_a_time(what: str) -> Iterator[None]:
    """`take_turn`을 with로 쓴다."""
    turn = take_turn(what)
    try:
        yield
    finally:
        turn.close()
