"""오라클 DB에 붙고, 표의 모양을 마이그레이션으로 맞춘다(ADR-0013, docs/db/model.md).

- 마이그레이션은 저장소 ``db/migrations/NNNN_이름.sql``이다.
  문장마다 끝에 ``/`` 한 줄이 있다. 적용한 것은 ``schema_migration``에 번호와
  파일 지문을 남긴다. 적용한 파일이 바뀌면 멈춘다.
- 표 주인(``PTAH_OWNER``)만 DDL을 한다.
  앱(``PTAH_APP``)은 필요한 표의 읽기·쓰기만 갖는다.
- 비밀번호와 인증서는 키체인에서 읽는다.
  값을 출력하거나 파일, 명령 인자에 남기지 않는다.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import oracledb

MIGRATIONS = Path(__file__).resolve().parents[3] / "db" / "migrations"
_FILE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
_SPLIT = re.compile(r"^/\s*$", re.M)

# 앱이 읽고 쓰는 표. schema_migration은 읽기만 한다
APP_TABLES = (
    "album",
    "track",
    "playlist",
    "playlist_track",
    "lyrics_edit",
    "lyrics_keep",
    "change_set",
    "track_change",
    "artist_alias",
    "artist_alias_change",
)
APP_SEQUENCES = ("change_set_seq",)
APP_FUNCTIONS = ("ptah_bytes",)


class MigrationError(Exception):
    """마이그레이션을 적용할 수 없다. 아무것도 더 하지 않고 멈춘다."""


@dataclass(frozen=True)
class Migration:
    """마이그레이션 파일 하나."""

    version: str
    path: Path
    sha256: str

    def statements(self) -> list[str]:
        """``/`` 한 줄로 나눈 문장들. 주석만 있는 조각은 뺀다."""
        parts = _SPLIT.split(self.path.read_text(encoding="utf-8"))
        out = []
        for part in parts:
            body = part.strip()
            code = "\n".join(
                line for line in body.splitlines() if not line.lstrip().startswith("--")
            ).strip()
            if code:
                out.append(body)
        return out


def migrations(folder: Path = MIGRATIONS) -> list[Migration]:
    """번호 순서의 마이그레이션. 이름이 규칙에 맞지 않거나 번호가 겹치면 멈춘다."""
    found: list[Migration] = []
    for path in sorted(folder.glob("*.sql")):
        m = _FILE.match(path.name)
        if not m:
            raise MigrationError(f"마이그레이션 이름이 규칙에 맞지 않아요: {path.name}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        found.append(Migration(m.group(1), path, digest))
    versions = [m.version for m in found]
    if len(set(versions)) != len(versions):
        raise MigrationError("마이그레이션 번호가 겹쳐요")
    return found


def _exists(cur: oracledb.Cursor, table: str) -> bool:
    cur.execute(
        "SELECT COUNT(*) FROM user_tables WHERE table_name = :t", t=table.upper()
    )
    row = cur.fetchone()
    return bool(row and row[0])


def migrate(
    owner: oracledb.Connection, app_user: str, folder: Path = MIGRATIONS
) -> list[str]:
    """표 주인 연결로 아직 적용하지 않은 마이그레이션을 차례로 적용한다.

    적용한 파일의 지문이 바뀌었으면 아무것도 하지 않고 멈춘다.
    끝나면 앱 사용자에게 표의 읽기·쓰기를 준다(여러 번 해도 같다).

    Returns:
        이번에 적용한 번호들.

    Raises:
        MigrationError: 적용한 파일이 바뀌었거나, 문장이 실패했다.
    """
    cur = owner.cursor()
    if not _exists(cur, "schema_migration"):
        cur.execute(
            """CREATE TABLE schema_migration (
              version    VARCHAR2(4) NOT NULL
                CONSTRAINT schema_migration_pk PRIMARY KEY,
              sha256     CHAR(64) NOT NULL,
              applied_at TIMESTAMP(6) DEFAULT SYS_EXTRACT_UTC(SYSTIMESTAMP) NOT NULL)"""
        )
    cur.execute("SELECT version, sha256 FROM schema_migration")
    applied = {v: s for v, s in cur.fetchall()}
    done: list[str] = []
    for m in migrations(folder):
        if m.version in applied:
            if applied[m.version] != m.sha256:
                raise MigrationError(
                    f"이미 적용한 마이그레이션 {m.version}의 파일이 바뀌었어요. "
                    "새 번호로 더해 주세요"
                )
            continue
        for sql in m.statements():
            try:
                cur.execute(sql)
            except oracledb.Error as e:
                raise MigrationError(
                    f"마이그레이션 {m.version}이 실패했어요: {e}"
                ) from e
        # 트리거나 뷰는 틀려도 만들어지고 쓸 때에야 실패한다. 여기서 막는다
        cur.execute(
            "SELECT name, type, line, text FROM user_errors ORDER BY name, sequence"
        )
        if errors := cur.fetchall():
            name, kind, line, text = errors[0]
            owner.rollback()
            raise MigrationError(
                f"마이그레이션 {m.version}의 {kind} {name}에 오류가 있어요"
                f"({line}줄: {text.strip()})"
            )
        cur.execute(
            "INSERT INTO schema_migration (version, sha256) VALUES (:1, :2)",
            [m.version, m.sha256],
        )
        owner.commit()
        done.append(m.version)
    grant(owner, app_user)
    return done


def grant(owner: oracledb.Connection, app_user: str) -> None:
    """앱 사용자에게 필요한 표의 읽기·쓰기, 시퀀스 사용, 함수 실행만 준다."""
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,29}", app_user):
        raise MigrationError("앱 사용자 이름이 규칙에 맞지 않아요")
    cur = owner.cursor()
    for table in APP_TABLES:
        cur.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {app_user}")
    cur.execute(f"GRANT SELECT ON schema_migration TO {app_user}")
    for sequence in APP_SEQUENCES:
        cur.execute(f"GRANT SELECT ON {sequence} TO {app_user}")
    for function in APP_FUNCTIONS:
        cur.execute(f"GRANT EXECUTE ON {function} TO {app_user}")


def applied(conn: oracledb.Connection, owner: str) -> list[str]:
    """그 DB에 적용된 마이그레이션 번호들."""
    cur = conn.cursor()
    cur.execute(f"SELECT version FROM {owner}.schema_migration ORDER BY version")
    return [r[0] for r in cur.fetchall()]
