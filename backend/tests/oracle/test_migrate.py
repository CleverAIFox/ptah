"""마이그레이션: 다시 돌려도 같고, 적용한 파일이 바뀌면 멈추며, 앱은 DDL을 못 한다."""

from __future__ import annotations

import shutil
from pathlib import Path

import oracledb
import pytest

from ptah import db, keychain, setup_oracle

from .conftest import APP, DSN, OWNER, PASSWORD


def test_again_changes_nothing(oracle_owner: oracledb.Connection) -> None:
    assert db.migrate(oracle_owner, APP) == []
    assert db.applied(oracle_owner, "PTAH_OWNER_T") == [
        m.version for m in db.migrations()
    ]


def test_changed_file_stops(oracle_owner: oracledb.Connection, tmp_path: Path) -> None:
    folder = tmp_path / "m"
    shutil.copytree(db.MIGRATIONS, folder)
    first = sorted(folder.glob("*.sql"))[0]
    first.write_text(first.read_text() + "\n-- 바꿈\n")
    with pytest.raises(db.MigrationError, match="바뀌었어요"):
        db.migrate(oracle_owner, APP, folder)


def test_bad_names_stop(tmp_path: Path) -> None:
    (tmp_path / "1_x.sql").write_text("SELECT 1 FROM dual\n/\n")
    with pytest.raises(db.MigrationError, match="이름"):
        db.migrations(tmp_path)


def test_statements_split_on_slash_lines(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text(
        "-- 주석만\n/\nCREATE TABLE a (x NUMBER)\n/\nBEGIN NULL; END;\n/\n"
    )
    assert db.migrations(tmp_path)[0].statements() == [
        "CREATE TABLE a (x NUMBER)",
        "BEGIN NULL; END;",
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE x (a NUMBER)",
        "DROP TABLE track",
        "ALTER TABLE track ADD (x NUMBER)",
        "INSERT INTO schema_migration (version, sha256)"
        " VALUES ('9999', RPAD('a', 64, 'a'))",
        "DELETE FROM schema_migration",
    ],
)
def test_app_cannot_change_schema(ora: oracledb.Connection, sql: str) -> None:
    with pytest.raises(oracledb.DatabaseError) as e:
        ora.cursor().execute(sql)
    # 01031: 권한 없음, 41900: 그 표에 그 일을 할 권한 없음(26ai)
    assert any(code in str(e.value) for code in ("ORA-01031", "ORA-41900"))


def test_app_can_read_migrations(ora: oracledb.Connection) -> None:
    assert db.applied(ora, "PTAH_OWNER_T")


def test_broken_trigger_stops(
    oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    """틀린 트리거는 만들어지기는 하지만, 마이그레이션이 그 자리에서 멈춘다."""
    folder = tmp_path / "m"
    shutil.copytree(db.MIGRATIONS, folder)
    (folder / "9999_broken.sql").write_text(
        "CREATE OR REPLACE TRIGGER broken_t BEFORE UPDATE ON lyrics_keep FOR EACH ROW\n"
        "BEGIN\n  :NEW.word := DECODE(:NEW.word, 'a', 'b', 'c');\nEND;\n/\n"
    )
    try:
        with pytest.raises(db.MigrationError, match="BROKEN_T"):
            db.migrate(oracle_owner, APP, folder)
        assert "9999" not in db.applied(oracle_owner, "PTAH_OWNER_T")
    finally:
        oracle_owner.cursor().execute("DROP TRIGGER broken_t")


def test_migrate_command_needs_every_keychain_item(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        keychain, "read", lambda name: None if name.endswith("owner-password") else "v"
    )

    def never() -> None:
        raise AssertionError("키체인이 모자라면 DB에 닿지 않는다")

    assert setup_oracle.migrate_only(never, never, APP) == 1
    assert "ptah-db-owner-password" in capsys.readouterr().out


def test_migrate_command_reports_counts_only(
    oracle_owner: oracledb.Connection,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(keychain, "read", lambda name: "secret-value")
    woke: list[bool] = []
    got = setup_oracle.migrate_only(
        lambda: oracledb.connect(user=OWNER, password=PASSWORD, dsn=DSN),
        lambda: woke.append(True),
        APP,
    )
    out = capsys.readouterr().out
    assert got == 0 and woke == [True]
    assert "새로 할 것 없음" in out and "원래 표의 줄 수가 그대로" in out
    assert "secret-value" not in out
