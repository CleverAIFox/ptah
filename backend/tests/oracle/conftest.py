"""오라클 공식 무료 컨테이너에 붙는 시험(ADR-0013).

`PTAH_TEST_ORACLE_DSN`(예: 127.0.0.1:15210/FREEPDB1)과
`PTAH_TEST_ORACLE_PASSWORD`(SYSTEM)로 붙는다.
진짜 오라클에는 붙지 않는다. 시험의 곡은 지어낸 것이다. 값이 없으면 건너뛰되,
`PTAH_REQUIRE_ORACLE=1`이면(CI의 oracle 작업) 건너뛰지 않고 실패한다.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import oracledb
import pytest

from ptah import db

OWNER = "PTAH_OWNER_T"
APP = "PTAH_APP_T"
CLEAR = (
    "artist_alias_change",
    "artist_alias",
    "lyrics_edit",
    "track_change",
    "change_set",
    "playlist_track",
    "playlist",
    "lyrics_keep",
    "track",
    "album",
)

DSN = os.environ.get("PTAH_TEST_ORACLE_DSN")
SYSTEM_PASSWORD = os.environ.get("PTAH_TEST_ORACLE_PASSWORD")
# 시험 계정은 컨테이너의 비밀번호를 같이 쓴다. 파일에 비밀번호를 적지 않는다
PASSWORD = SYSTEM_PASSWORD or ""


def _system() -> oracledb.Connection:
    if not DSN or not SYSTEM_PASSWORD:
        if os.environ.get("PTAH_REQUIRE_ORACLE"):
            pytest.fail("오라클 시험 컨테이너가 없다(PTAH_TEST_ORACLE_DSN)")
        pytest.skip("오라클 시험 컨테이너가 없다(PTAH_TEST_ORACLE_DSN)")
    return oracledb.connect(user="system", password=SYSTEM_PASSWORD, dsn=DSN)


def _make_users(system: oracledb.Connection) -> None:
    cur = system.cursor()
    for user in (APP, OWNER):
        cur.execute("SELECT COUNT(*) FROM dba_users WHERE username = :u", u=user)
        if cur.fetchone()[0]:
            cur.execute(f"DROP USER {user} CASCADE")
    cur.execute(
        "SELECT property_value FROM database_properties"
        " WHERE property_name = 'DEFAULT_PERMANENT_TABLESPACE'"
    )
    space = cur.fetchone()[0]  # 가벼운 판에는 USERS가 없다
    cur.execute(
        f'CREATE USER {OWNER} IDENTIFIED BY "{PASSWORD}" QUOTA UNLIMITED ON {space}'
    )
    cur.execute(
        f"GRANT CREATE SESSION, CREATE TABLE, CREATE VIEW, CREATE TRIGGER, "
        f"CREATE SEQUENCE, CREATE PROCEDURE TO {OWNER}"
    )
    cur.execute(f'CREATE USER {APP} IDENTIFIED BY "{PASSWORD}"')
    cur.execute(f"GRANT CREATE SESSION TO {APP}")


@pytest.fixture(scope="session")
def oracle_owner() -> Iterator[oracledb.Connection]:
    """마이그레이션을 적용한 표 주인 연결. 시험을 돌릴 때마다 계정을 새로 만든다."""
    system = _system()
    _make_users(system)
    owner = oracledb.connect(user=OWNER, password=PASSWORD, dsn=DSN)
    db.migrate(owner, APP)
    yield owner
    owner.close()
    system.close()


@pytest.fixture(scope="session")
def app_pool(oracle_owner: oracledb.Connection) -> Iterator[oracledb.ConnectionPool]:
    """앱 사용자의 연결 풀. 앱처럼 연결을 다시 쓴다.

    매번 새로 붙으면 CI의 컨테이너 리스너가 거부한다(ORA-12516).
    """
    pool = oracledb.create_pool(user=APP, password=PASSWORD, dsn=DSN, min=0, max=4)
    yield pool
    pool.close(force=True)


@pytest.fixture
def ora(
    oracle_owner: oracledb.Connection, app_pool: oracledb.ConnectionPool
) -> Iterator[oracledb.Connection]:
    """비운 표에 앱 사용자로 붙은 연결(풀에서)."""
    cur = oracle_owner.cursor()
    for table in CLEAR:
        cur.execute(f"DELETE FROM {table}")
    oracle_owner.commit()
    app = app_pool.acquire()
    app.cursor().execute(f"ALTER SESSION SET CURRENT_SCHEMA = {OWNER}")
    yield app
    app.rollback()
    app.close()
