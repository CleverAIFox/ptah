"""PostgreSQL로 도는 시험. 계정이 환경에 없으면 건너뛴다.

    just test-db

`ptah_test`의 public 스키마를 지우고 새로 만든다. 진짜 DB `ptah`는 건드리지 않는다.
"""

import os

import pytest

from ptah import db

TEST_DB = "ptah_test"


@pytest.fixture
def pg(monkeypatch, tmp_path):
    if not os.environ.get("PTAH_DB_USER"):
        pytest.skip("계정이 없다: just test-db로 실행한다")
    if tools := os.environ.get("PTAH_TEST_PG"):  # 컨테이너 없이 돌릴 때만
        monkeypatch.setattr(db, "PG", tools.split())
        monkeypatch.setattr(db, "ADMIN", os.environ["PTAH_DB_USER"])
    with db.connect(TEST_DB) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("CREATE SCHEMA public")
    home = tmp_path / "SSD"
    home.mkdir()
    return home


@pytest.fixture
def conn(pg):
    db.prepare(pg, TEST_DB)
    with db.connect(TEST_DB) as c:
        yield c
