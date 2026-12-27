"""DB 파일까지 쓰는 시험. 시험마다 임시 폴더에 `ptah_test.sqlite3`를 새로 만든다.

진짜 DB(`~/Library/Application Support/Ptah`)와 SSD는 건드리지 않는다.
"""

import pytest

from ptah import db


@pytest.fixture
def pg(tmp_path):
    """임시 SSD의 맨 위. 이름은 PostgreSQL 때의 시험을 그대로 옮기려고 남겼다."""
    home = tmp_path / "SSD"
    home.mkdir()
    return home


@pytest.fixture
def conn(pg):
    db.prepare(pg)
    with db.connect() as c:
        yield c


@pytest.fixture
def stamped(monkeypatch):
    """넣는 곡마다 확인 도장까지 찍는다. 확인 단계를 보지 않는 시험이 쓴다."""
    from ptah import cli, register

    real = register.save

    def save(conn, song):
        done = real(conn, song)
        conn.execute(
            f"UPDATE track SET verified_at = {db.NOW} WHERE verified_at IS NULL"
        )
        return done

    monkeypatch.setattr(cli, "ask_judge", lambda: lambda *_: "맞음")
    monkeypatch.setattr(cli, "unload", lambda _: None)
    monkeypatch.setattr(register, "save", save)
    monkeypatch.setattr(cli, "save", save)
