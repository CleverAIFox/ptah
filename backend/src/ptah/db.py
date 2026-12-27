"""DB 파일에 붙고, 표를 최신으로 맞추고, SSD에 백업하고 되살린다.

DB는 맥 안의 SQLite 파일 하나다(`~/Library/Application Support/Ptah/ptah.sqlite3`).
SSD를 뽑아도 깨지지 않게 SSD에는 두지 않고, SSD에는 백업만 둔다.
"""

import fcntl
import hashlib
import os
import sqlite3
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from typing import Literal, Self

from .home import OWN

KEEP = 10  # SSD에 남기는 백업 수
SUFFIX = ".sqlite3"
DEFAULT = Path.home() / "Library" / "Application Support" / "Ptah" / f"ptah{SUFFIX}"
WAIT_MS = 10_000  # 다른 프로세스가 쓰는 중이면 이만큼 기다린다
NOW = "strftime('%Y-%m-%d %H:%M:%f', 'now')"  # 지금(UTC). 시각은 이 모양의 글로 둔다


class DbProblem(Exception):
    """DB를 쓸 수 없는 이유."""


class Busy(Exception):
    """다른 곳에서 곡을 바꾸는 일이 돌고 있다."""


def path() -> Path:
    """쓰는 DB 파일. 시험은 `PTAH_DB`로 임시 파일을 준다."""
    return Path(os.environ.get("PTAH_DB") or DEFAULT)


# ── 연결: DB에 쓰는 문은 이것 하나다


def _nfc(text: object) -> bool:
    return not isinstance(text, str) or unicodedata.is_normalized("NFC", text)


def _lower(text: str | None) -> str | None:
    return text.lower() if isinstance(text, str) else text


def _sha256(data: object) -> bytes | None:
    return hashlib.sha256(data).digest() if isinstance(data, bytes) else None


class Conn(sqlite3.Connection):
    """ptah의 연결. with가 끝나면 닫힌다."""

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """한 묶음으로 쓴다. 실패하면 모두 되돌린다. 안에서 또 부르면 저장점이다."""
        if self.in_transaction:
            name = f"p{os.urandom(4).hex()}"
            self.execute(f"SAVEPOINT {name}")
            try:
                yield
            except BaseException:
                self.execute(f"ROLLBACK TO {name}")
                self.execute(f"RELEASE {name}")
                raise
            self.execute(f"RELEASE {name}")
            return
        self.execute("BEGIN IMMEDIATE")  # 쓰는 쪽은 처음부터 하나만
        try:
            yield
        except BaseException:
            self.execute("ROLLBACK")
            raise
        self.execute("COMMIT")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> Literal[False]:
        self.close()
        return False


def _open(file: Path, *, read_only: bool = False) -> Conn:
    """함수와 외래 키 검사를 켠 연결. 표의 검사가 nfc 같은 함수를 부른다."""
    uri = f"{file.resolve().as_uri()}?mode={'ro' if read_only else 'rwc'}"
    conn = sqlite3.connect(
        uri, uri=True, autocommit=True, factory=Conn, timeout=WAIT_MS / 1000
    )
    conn.create_function("nfc", 1, _nfc, deterministic=True)
    conn.create_function("ptah_lower", 1, _lower, deterministic=True)
    conn.create_function("sha256", 1, _sha256, deterministic=True)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {WAIT_MS}")
    return conn


def connect(file: Path | None = None) -> Conn:
    """DB에 붙는다. 없는 DB를 새로 만들지 않는다. 처음 만드는 일은 `prepare`가 한다."""
    file = file or path()
    if not file.is_file():
        raise DbProblem(f"DB가 없습니다. just ptah up을 먼저 하세요: {file}")
    try:
        conn = _open(file)
        conn.execute("PRAGMA journal_mode = WAL")  # 읽는 화면이 쓰는 명령을 막지 않는다
    except sqlite3.Error as e:
        raise DbProblem(f"DB를 열지 못했습니다: {e}") from e
    return conn


# ── 차례: 곡을 바꾸는 일은 명령줄과 화면 서버를 통틀어 한 번에 하나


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

    DB 옆의 잠금 파일에 flock을 건다. 같은 프로세스 안에서도 다시 열면 막힌다.
    """
    lock = path().with_suffix(".turn")
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        holder = os.pread(fd, 200, 0).decode(errors="replace").strip() or "다른 작업"
        os.close(fd)
        raise Busy(f"{holder}이 아직 돌고 있습니다. 끝난 뒤 다시 하세요") from None
    os.ftruncate(fd, 0)
    os.pwrite(fd, what.encode(), 0)
    return Turn(fd)


@contextmanager
def one_at_a_time(what: str) -> Iterator[None]:
    """`take_turn`을 with로 쓴다. 명령줄의 add, lyrics, mp3, run, keep이 쓴다."""
    turn = take_turn(what)
    try:
        yield
    finally:
        turn.close()


# ── 백업과 되살리기


def backups(home: Path) -> list[Path]:
    """오래된 것부터 백업 파일. PostgreSQL 때의 .dump는 세지 않는다."""
    return sorted((home / OWN / "backup").glob(f"ptah-*{SUFFIX}"))


def _mark(file: Path) -> str:
    """파일 지문. 끝이 잘린 파일을 알아본다."""
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()[:16]


def check_file(file: Path) -> None:
    """끝까지 읽히고 표의 규칙과 외래 키가 모두 맞는지 본다."""
    try:
        with _open(file, read_only=True) as conn:
            result = conn.execute("PRAGMA integrity_check").fetchall()
            orphans = conn.execute("PRAGMA foreign_key_check").fetchall()
    except sqlite3.Error as e:
        raise DbProblem(f"DB 파일을 읽지 못했습니다: {e}") from e
    if result != [("ok",)] or orphans:
        raise DbProblem(f"DB 파일이 맞지 않습니다: {result[:3]} {orphans[:3]}")


def _sync(file: Path) -> None:
    fd = os.open(file, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _copy(src: sqlite3.Connection, target: Path) -> None:
    """SQLite의 온라인 백업으로 파일 하나에 옮겨 쓴다. 쓰는 중이어도 된다."""
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode = DELETE")  # -wal 없이 파일 하나로 끝나게
    finally:
        dst.close()
    _sync(target)


def backup(home: Path, file: Path | None = None) -> Path:
    """DB를 SSD에 백업하고, 백업을 열어 검사한 뒤에 지문을 붙인 이름을 준다."""
    return _backup_into(home / OWN / "backup", file)


def _backup_into(folder: Path, file: Path | None = None) -> Path:
    """폴더 하나에 검사한 백업을 남기고, 최근 KEEP개만 둔다."""
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f"ptah-{datetime.now():%Y%m%d-%H%M%S-%f}.part"
    try:
        with connect(file) as src:
            try:
                _copy(src, part)
            except sqlite3.Error as e:
                raise DbProblem(f"백업 실패: {e}") from e
        try:
            check_file(part)
        except DbProblem as e:
            raise DbProblem(f"백업 확인 실패: {e}") from e
        done = part.with_name(f"{part.stem}-{_mark(part)}{SUFFIX}")
        part.replace(done)
    finally:
        part.unlink(missing_ok=True)
    for old in sorted(folder.glob(f"ptah-*{SUFFIX}"))[:-KEEP]:
        old.unlink()
    return done


def restore(source: Path, target: Path) -> None:
    """백업을 검사한 뒤 옆의 새 파일로 옮겨 쓰고, 다 되면 제자리에 놓는다."""
    if not source.stem.endswith(_mark(source)):
        raise DbProblem(f"백업이 깨졌습니다. 치우면 그 앞의 백업을 씁니다: {source}")
    check_file(source)
    part = target.with_name(target.name + ".part")
    try:
        with _open(source, read_only=True) as src:
            _copy(src, part)
        check_file(part)
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)


def _pending(conn: Conn) -> list[tuple[str, str]]:
    """아직 적용하지 않은 `schema/NNNN_*.sql`의 (번호, SQL). 번호 순서."""
    conn.execute("CREATE TABLE IF NOT EXISTS applied (name TEXT PRIMARY KEY) STRICT")
    done = {name for (name,) in conn.execute("SELECT name FROM applied").fetchall()}
    found = []
    for sql in sorted(files("ptah").joinpath("schema").iterdir(), key=lambda p: p.name):
        number = sql.name.partition("_")[0]
        if number in done or not sql.name.endswith(".sql"):
            continue
        found.append((number, sql.read_text(encoding="utf-8")))
    return found


def _migrate(conn: Conn, pending: list[tuple[str, str]]) -> list[str]:
    """SQL을 번호 순서로 하나씩 묶어 적용한다. 실패하면 그것만 되돌리고 멈춘다."""
    new = []
    for number, script in pending:
        try:
            conn.executescript(
                f"BEGIN IMMEDIATE;\n{script}\n;\n"
                f"INSERT INTO applied VALUES ('{number}');\nCOMMIT;"
            )
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        new.append(number)
    return new


def prepare(home: Path | None, file: Path | None = None) -> str:
    """DB가 없으면 가장 새 백업에서 되살리고, 표를 최신으로 맞춘다.

    DB가 없는데 SSD도 없으면 멈춘다. 백업이 있는 줄 모르고 새로 시작하지 않는다.
    """
    file = file or path()
    did = "그대로"
    existed = file.is_file()
    if not existed:
        if home is None:
            raise DbProblem("DB가 없습니다. 백업이 있는 SSD를 꽂으세요")
        file.parent.mkdir(parents=True, exist_ok=True)
        if dumps := backups(home):
            restore(dumps[-1], file)
            did = f"{dumps[-1].name}에서 되살림"
        else:
            _open(file).close()
            did = "새로 만듦"
    with connect(file) as conn:
        pending = _pending(conn)
        if pending and existed:
            # 표 모양을 바꾸는 새 판: 바꾸기 전에 백업한다. SSD가 없으면 DB 옆에 둔다
            if home is not None:
                backup(home, file)
            else:
                _backup_into(file.parent / "backup", file)
        if new := _migrate(conn, pending):
            did += f", 표 적용 {' '.join(new)}"
    return did
