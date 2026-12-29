"""앱이 오라클 Autonomous DB에 붙는다(ADR-0013).

- mTLS로 붙는다(python-oracledb Thin). 지갑(wallet)과 비밀번호는 키체인에 있다.
  지갑 파일은 앱이 도는 동안만 주인만 읽는 폴더에 두고, 끝나면 지운다.
- 무료 DB는 7일 동안 쓰지 않으면 멈춘다. 붙지 못하면 상태를 보고, 멈췄으면 깨운다.
  깨우는 동안 화면에 "보관함을 깨우는 중이에요"와 진행을 보인다.
- 인터넷이 없으면 Offline이다. 화면은 빈 보관함이 아니라 연결 안 됨을 보인다.
"""

from __future__ import annotations

import atexit
import base64
import errno
import io
import logging
import os
import shutil
import socket
import stat
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import oracledb

from . import keychain
from .objects import oci_config

log = logging.getLogger("ptah.oracle")

WALLET_NAME = "ptah-db-wallet"  # 지갑 zip을 base64 한 줄로
WALLET_PASSWORD_NAME = "ptah-db-wallet-password"
APP_PASSWORD_NAME = "ptah-db-app-password"
APP_USER = "PTAH_APP"
OWNER = "PTAH_OWNER"
CACHE = Path.home() / "Library" / "Caches" / "Ptah"
WAKING = "보관함을 깨우는 중이에요"
OFFLINE = "인터넷에 연결되지 않았어요"
WAKE_WAIT = 15 * 60  # 초. 보통 1~3분이다(확인 필요)

type Progress = Callable[[str, float], None]  # (문장, 0~1)


class Offline(Exception):
    """인터넷이 없거나 오라클에 닿지 않는다."""

    def __init__(self) -> None:
        super().__init__(OFFLINE)


class Asleep(Exception):
    """DB가 멈춰 있고 깨우지 못했다."""


@dataclass(frozen=True)
class Settings:
    """붙는 데 필요한 값. 계정 식별자는 키체인의 ptah-oci-config에 있다."""

    dsn: str  # 지갑의 tnsnames.ora 별칭(예: <이름>_tp)
    db_id: str  # Autonomous DB의 OCID. 깨울 때 쓴다
    password: str
    wallet: bytes
    wallet_password: str


def settings() -> Settings:
    """키체인에서 읽는다. 값을 출력하지 않는다.

    Raises:
        Asleep: 키체인에 없다.
    """
    config = oci_config()
    wallet = keychain.read(WALLET_NAME)
    wallet_password = keychain.read(WALLET_PASSWORD_NAME)
    password = os.environ.get("PTAH_DB_PASSWORD") or keychain.read(APP_PASSWORD_NAME)
    if not (wallet and wallet_password and password):
        raise Asleep(
            "오라클 연결 정보가 없어요. 터미널에서 just ptah oracle-setup을 해 주세요"
        )
    return Settings(
        config["dsn"],
        config["db_id"],
        password,
        base64.b64decode(wallet),
        wallet_password,
    )


def _wallet_dir(wallet: bytes) -> Path:
    """지갑을 주인만 읽는 폴더에 푼다. 앱이 끝나면 지운다."""
    CACHE.mkdir(parents=True, exist_ok=True)
    for old in CACHE.glob("wallet-*"):  # 지난번에 꺼지며 남은 것
        pid = old.name.removeprefix("wallet-")
        if not pid.isdigit() or not _alive(int(pid)):
            shutil.rmtree(old, ignore_errors=True)
    folder = CACHE / f"wallet-{os.getpid()}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(mode=stat.S_IRWXU)
    with zipfile.ZipFile(io.BytesIO(wallet)) as z:
        for name in ("ewallet.pem", "tnsnames.ora"):
            target = folder / name
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(z.read(name))
    atexit.register(shutil.rmtree, folder, True)
    return folder


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _is_offline(e: oracledb.Error) -> bool:
    text = str(e)
    # DPY-6005: 붙지 못함, DPY-4011: 연결이 끊김, ORA-12170: 시간 초과
    return any(code in text for code in ("DPY-6005", "DPY-4011", "ORA-12170"))


_NET_ERRNOS = {
    errno.EADDRNOTAVAIL,
    errno.ENETDOWN,
    errno.ENETUNREACH,
    errno.EHOSTUNREACH,
    errno.ETIMEDOUT,
}


def is_offline(e: BaseException | None) -> bool:
    """오류의 사슬(원인과 맥락) 어디에든 인터넷 끊김이 있으면 참.

    풀에서 받은 연결이 이미 끊겼으면 오류는 SQL을 돌릴 때 나고(DPY-4011),
    되돌리기에서 다른 오류(DPY-1001)가 그것을 덮는다. 그래서 사슬을 따라간다.
    """
    seen: set[int] = set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if isinstance(e, Offline):
            return True
        if isinstance(e, oracledb.Error) and _is_offline(e):
            return True
        if isinstance(e, ConnectionError | socket.gaierror):
            return True
        if isinstance(e, OSError) and e.errno in _NET_ERRNOS:
            return True
        e = e.__cause__ or e.__context__
    return False


def _is_stopped(e: oracledb.Error) -> bool:
    # 멈춘 DB는 리스너가 서비스를 모른다고 답한다(ORA-12514).
    # 확인 필요: 실제로 멈춰 보고 고친다
    return any(code in str(e) for code in ("ORA-12514", "DPY-6000", "DPY-6001"))


class Database:
    """앱이 쓰는 연결 풀. `connect`를 Library에 넘긴다."""

    def __init__(self, s: Settings | None = None) -> None:
        self._s = s or settings()
        self._folder: Path | None = None
        self._pool: oracledb.ConnectionPool | None = None

    def _make_pool(self) -> oracledb.ConnectionPool:
        if self._folder is None:
            self._folder = _wallet_dir(self._s.wallet)
        return oracledb.create_pool(
            user=APP_USER,
            password=self._s.password,
            dsn=self._s.dsn,
            config_dir=str(self._folder),
            wallet_location=str(self._folder),
            wallet_password=self._s.wallet_password,
            min=0,
            max=4,
            increment=1,
            tcp_connect_timeout=10,
            retry_count=0,
        )

    def connect(self) -> oracledb.Connection:
        """연결 하나. 표 주인의 스키마를 기본으로 둔다.

        Raises:
            Offline: 인터넷이 없다.
        """
        if self._pool is None:
            self._pool = self._make_pool()
        try:
            conn = self._pool.acquire()
        except oracledb.Error as e:
            if _is_offline(e):
                raise Offline() from e
            raise
        conn.current_schema = OWNER
        return conn

    def open(self, progress: Progress | None = None) -> None:
        """붙어 본다. 멈췄으면 깨우고, 깰 때까지 기다린다.

        Raises:
            Offline: 인터넷이 없다.
            Asleep: 깨우지 못했다.
        """
        try:
            self.connect().close()
            return
        except Offline:
            raise
        except oracledb.Error as e:
            if not _is_stopped(e):
                raise
            log.info("DB가 멈춰 있어 깨운다")
        wake(self._s.db_id, progress)
        self.connect().close()

    def close(self) -> None:
        """풀을 닫고 지갑 파일을 지운다."""
        if self._pool is not None:
            self._pool.close(force=True)
            self._pool = None
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None


def _db_client() -> Any:
    import oci

    config = oci_config()
    sdk = {
        k: config[k]
        for k in ("user", "tenancy", "fingerprint", "region", "key_content")
    }
    return oci.database.DatabaseClient(sdk)


def state(db_id: str, client: Any = None) -> str:
    """DB의 상태(AVAILABLE, STOPPED, STARTING 등)."""
    client = client or _db_client()
    return str(client.get_autonomous_database(db_id).data.lifecycle_state)


def wake(
    db_id: str,
    progress: Progress | None = None,
    client: Any = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """멈춘 DB를 깨우고 쓸 수 있을 때까지 기다린다.

    Raises:
        Asleep: 정한 시간 안에 깨지 않았거나 깨울 수 없는 상태다.
    """
    client = client or _db_client()
    say = progress or (lambda _text, _done: None)
    now = state(db_id, client)
    if now == "STOPPED":
        say(WAKING, 0.05)
        client.start_autonomous_database(db_id)
    elif now not in ("STARTING", "AVAILABLE"):
        raise Asleep(f"보관함을 깨울 수 없는 상태예요({now}). 잠시 뒤 다시 열어 주세요")
    start = clock()
    while (now := state(db_id, client)) != "AVAILABLE":
        spent = clock() - start
        if spent > WAKE_WAIT or now not in ("STOPPED", "STARTING"):
            raise Asleep(f"보관함이 깨지 않았어요({now}). 잠시 뒤 다시 열어 주세요")
        say(WAKING, min(0.95, 0.05 + spent / 180))  # 보통 3분 안이다
        sleep(5)
    say(WAKING, 1.0)
