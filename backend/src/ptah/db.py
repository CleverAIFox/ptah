"""DB에 붙고, 표를 최신으로 맞추고, SSD에 백업하고 되살린다."""

import hashlib
import os
import subprocess
from datetime import datetime
from importlib.resources import files
from pathlib import Path

import psycopg

from .home import OWN

DB = "ptah"
KEEP = 10  # SSD에 남기는 백업 수
# pg_dump는 서버와 같은 판이어야 해서 컨테이너 안의 것을 쓴다(compose.yaml)
PG = ["docker", "exec", "-i", "ptah-postgres"]
ADMIN = "postgres"


class DbProblem(Exception):
    """DB를 쓸 수 없는 이유."""


def connect(dbname: str = DB) -> psycopg.Connection:
    """계정은 `just secret run`이 환경 변수로 넘긴다."""
    try:
        user, password = os.environ["PTAH_DB_USER"], os.environ["PTAH_DB_PASSWORD"]
    except KeyError as e:
        raise DbProblem(f"{e.args[0]}이 없습니다. just ptah로 실행하세요") from None
    try:
        return psycopg.connect(
            host="127.0.0.1",
            port=int(os.environ.get("PTAH_DB_PORT", "5433")),
            dbname=dbname,
            user=user,
            password=password,
            autocommit=True,
        )
    except psycopg.OperationalError as e:
        raise DbProblem(f"DB에 연결하지 못했습니다. just up을 먼저 하세요: {e}") from e


def _run(args: list[str], what: str, **files: object) -> bytes:
    done = subprocess.run(
        [*PG, *args],
        stdin=files.get("stdin", subprocess.DEVNULL),  # type: ignore[arg-type]
        stdout=files.get("stdout", subprocess.PIPE),  # type: ignore[arg-type]
        stderr=subprocess.PIPE,
        check=False,
    )
    if done.returncode:
        raise DbProblem(f"{what} 실패: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout or b""


def backups(home: Path) -> list[Path]:
    """오래된 것부터 백업 파일."""
    return sorted((home / OWN / "backup").glob("ptah-*.dump"))


def _mark(path: Path) -> str:
    """파일 지문. pg_restore는 끝이 조금 잘린 파일을 오류 없이 읽는다."""
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()[:16]


def backup(home: Path, dbname: str = DB) -> Path:
    """백업을 쓰고, 끝까지 읽히는지 본 뒤에 지문을 붙인 이름을 준다."""
    folder = home / OWN / "backup"
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f"ptah-{datetime.now():%Y%m%d-%H%M%S-%f}.part"
    try:
        with part.open("wb") as out:
            _run(["pg_dump", "-U", ADMIN, "-Fc", dbname], "백업", stdout=out)
            out.flush()
            os.fsync(out.fileno())
        with part.open("rb") as written:
            # 목차만이 아니라 내용까지 끝까지 풀어 본다
            _run(["pg_restore", "-f", "/dev/null"], "백업 확인", stdin=written)
        path = part.with_name(f"{part.stem}-{_mark(part)}.dump")
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)
    for old in backups(home)[:-KEEP]:
        old.unlink()
    return path


def _restore(path: Path, dbname: str) -> None:
    if not path.stem.endswith(_mark(path)):
        raise DbProblem(f"백업이 깨졌습니다. 치우면 그 앞의 백업을 씁니다: {path}")
    owner = os.environ["PTAH_DB_USER"]
    args = ["pg_restore", "-U", ADMIN, "-d", dbname, "--no-owner", f"--role={owner}"]
    args += ["--single-transaction", "--exit-on-error"]
    with path.open("rb") as dump:
        _run(args, f"되살리기({path.name})", stdin=dump)


def _migrate(conn: psycopg.Connection) -> list[str]:
    """아직 적용하지 않은 `schema/NNNN_*.sql`을 번호 순서로 적용한다."""
    conn.execute("CREATE TABLE IF NOT EXISTS applied (name text PRIMARY KEY)")
    done = {name for (name,) in conn.execute("SELECT name FROM applied").fetchall()}
    new = []
    for sql in sorted(files("ptah").joinpath("schema").iterdir(), key=lambda p: p.name):
        number = sql.name.partition("_")[0]
        if number in done or not sql.name.endswith(".sql"):
            continue
        with conn.transaction():
            conn.execute(sql.read_bytes())
            conn.execute("INSERT INTO applied VALUES (%s)", (number,))
        new.append(number)
    return new


def prepare(home: Path | None, dbname: str = DB) -> str:
    """빈 DB면 가장 새 백업에서 되살리고, 표를 최신으로 맞춘다.

    빈 DB인데 SSD가 없으면 멈춘다. 백업이 있는 줄 모르고 새로 시작하지 않는다.
    """
    did = "그대로"
    with connect(dbname) as conn:
        row = conn.execute("SELECT to_regclass('applied') IS NULL").fetchone()
        if row and row[0]:
            if home is None:
                raise DbProblem("DB가 비어 있습니다. 백업이 있는 SSD를 꽂으세요")
            if dumps := backups(home):
                _restore(dumps[-1], dbname)
                did = f"{dumps[-1].name}에서 되살림"
            else:
                did = "새로 만듦"
        if new := _migrate(conn):
            did += f", 표 적용 {' '.join(new)}"
    return did
