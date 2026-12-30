"""오라클 보관함을 허깅페이스에 백업하고, 백업만으로 빈 DB에 되살린다(ADR-0013).

- 백업: 모든 표(한 때의 모습)와 앨범아트, mp3. 파일은 sha256 이름으로 한 번만 올린다.
- 복원: 곡이 하나라도 있는 DB에는 하지 않는다. 번호(id)는 그대로 둔다.
  표 주인 연결로 한다. 끝나면 자동 번호가 되살린 번호와 겹치지 않게 맞춘다.
- 대조: 표마다 모든 줄과 칸, 파일마다 sha256을 견준다.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import oracledb

from . import backup, jobs
from .library import Library
from .objects import Objects

# 넣는 차례(외래 키). 지우는 차례는 거꾸로다
ORDER = (
    "album",
    "track",
    "playlist",
    "playlist_track",
    "lyrics_keep",
    "artist_alias",
    "change_set",
    "track_change",
    "artist_alias_change",
    "lyrics_edit",
)
# 0003에서 더한 표. 그 전의 백업에는 없으니 0줄로 본다. 다른 표가 빠졌으면 깨진 백업이다
LATER = ("artist_alias", "artist_alias_change")
_IDENTITY = {
    "album": "album_id",
    "track": "track_id",
    "playlist": "playlist_id",
    "lyrics_edit": "edit_id",
}
_CLOBS = {"lyrics_raw", "lyrics"}


class RestoreProblem(Exception):
    """되살리지 못했다. 아무것도 바꾸지 않았거나 되돌렸다."""


def file_keys(tables: Mapping[str, Sequence[Mapping[str, Any]]]) -> set[str]:
    """백업할 파일: 앨범아트 지문과 mp3 이름."""
    keys = {str(r["art_sha256"]) for r in tables["album"]}
    keys |= {str(r["mp3_key"]) for r in tables["track"]}
    keys |= {str(r["mp3_key"]) for r in tables["track_change"]}
    return keys


def take(lib: Library, objects: Objects, bucket: backup.Bucket) -> str:
    """지금의 보관함을 백업한다. manifest 경로를 돌려준다."""
    tables = lib.dump()
    arts = {str(r["art_sha256"]) for r in tables["album"]}

    def fetch(key: str) -> bytes:
        if key in arts:
            data = lib.art_by_sha(key)
            if data is None:
                raise backup.BackupError("앨범아트를 찾지 못했어요")
            return data
        return objects.get(key)

    return backup.write(bucket, tables, file_keys(tables), fetch)


def _when(value: object) -> object:
    if isinstance(value, str) and value.endswith("Z") and "T" in value:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=None)
    return value


def _empty(cur: oracledb.Cursor) -> bool:
    for table in ORDER:
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        if cur.fetchone()[0]:
            return False
    return True


def restore(
    owner: oracledb.Connection,
    objects: Objects,
    bucket: backup.Bucket,
    name: str | None = None,
) -> dict[str, int]:
    """백업 하나를 빈 DB와 빈 버킷 자리에 되살린다. 표마다 넣은 줄 수를 돌려준다.

    Raises:
        RestoreProblem: DB가 비어 있지 않다.
        backup.BackupError: 백업이 없거나 깨졌다.
    """
    got = backup.read(bucket, name)
    if missing := [t for t in ORDER if t not in got.tables and t not in LATER]:
        raise backup.BackupError(f"백업에 표가 빠졌어요: {', '.join(missing)}")
    cur = owner.cursor()
    if not _empty(cur):
        raise RestoreProblem("곡이 있는 보관함에는 되살리지 않아요. 빈 DB에만 해요")
    counts: dict[str, int] = {}
    try:
        for table in ORDER:  # 번호는 백업 그대로 둔다(비어 있는 번호가 있어도)
            given = got.tables.get(table, [])  # LATER의 표는 옛 백업에 없다
            rows = [{k: _when(v) for k, v in r.items()} for r in given]
            if table == "album":
                for r in rows:
                    art = got.file(str(r["art_sha256"]))
                    r["art"] = art
            counts[table] = len(rows)
            if not rows:
                continue
            columns = list(rows[0])
            binds = ", ".join(f":v_{c}" for c in columns)
            sizes: dict[str, Any] = {
                f"v_{c}": oracledb.DB_TYPE_CLOB for c in columns if c in _CLOBS
            }
            # 시각을 그냥 넘기면 DATE로 묶여 1초 아래가 사라진다
            sizes |= {
                f"v_{c}": oracledb.DB_TYPE_TIMESTAMP
                for c in columns
                if c.endswith("_at")
            }
            if table == "album":
                sizes["v_art"] = oracledb.DB_TYPE_BLOB
            if sizes:
                cur.setinputsizes(**sizes)
            cur.executemany(
                f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({binds})",
                [{f"v_{c}": r[c] for c in columns} for r in rows],
            )
        owner.commit()
    except BaseException:
        owner.rollback()
        for table in reversed(ORDER):
            cur.execute(f"DELETE FROM {table}")
        owner.commit()
        raise
    follow_numbers(cur)
    want = {str(r["mp3_key"]) for t in ("track", "track_change") for r in got.tables[t]}
    have = objects.list()
    with jobs.scratch("복원") as work:
        for key in sorted(want - set(have)):
            path = work / key
            path.write_bytes(got.file(key))
            objects.put(key, path)
            path.unlink()
    return counts


def follow_numbers(cur: oracledb.Cursor) -> None:
    """번호를 그대로 넣은 뒤, 다음 자동 번호가 넣은 번호와 겹치지 않게 맞춘다."""
    for table, column in _IDENTITY.items():
        cur.execute(
            f"ALTER TABLE {table} MODIFY {column}"
            " GENERATED BY DEFAULT AS IDENTITY (START WITH LIMIT VALUE)"
        )
    cur.execute("SELECT NVL(MAX(change_set_id), 0) FROM change_set")
    top = int(cur.fetchone()[0])
    cur.execute("SELECT change_set_seq.NEXTVAL FROM dual")
    gap = top - int(cur.fetchone()[0])
    if gap > 0:  # 시퀀스는 START WITH LIMIT VALUE가 없어 한 번 크게 건너뛴다
        cur.execute(f"ALTER SEQUENCE change_set_seq INCREMENT BY {gap}")
        cur.execute("SELECT change_set_seq.NEXTVAL FROM dual")
        cur.execute("ALTER SEQUENCE change_set_seq INCREMENT BY 1")


@dataclass
class Compared:
    """대조 결과. 다른 것이 없으면 same이 참이다."""

    tables: dict[str, int] = field(default_factory=dict)  # 표마다 견준 줄 수
    files: int = 0
    different: list[str] = field(default_factory=list)

    @property
    def same(self) -> bool:
        """하나도 다르지 않다."""
        return not self.different


def compare(
    tables_a: Mapping[str, Sequence[Mapping[str, Any]]],
    tables_b: Mapping[str, Sequence[Mapping[str, Any]]],
) -> Compared:
    """두 보관함의 표를 줄과 칸까지 견준다. 시각은 백업 글 모양으로 맞춰 본다."""
    out = Compared()
    for table in ORDER:
        a = backup.jsonl(tables_a.get(table, [])).splitlines()
        b = backup.jsonl(tables_b.get(table, [])).splitlines()
        out.tables[table] = len(a)
        if len(a) != len(b):
            out.different.append(f"{table}: 줄 수 {len(a)} ≠ {len(b)}")
            continue
        wrong = sum(1 for x, y in zip(a, b, strict=True) if x != y)
        if wrong:
            out.different.append(f"{table}: {wrong}줄이 다름")
    return out


def compare_files(
    keys: set[str], objects: Objects, bucket: backup.Bucket, lib: Library
) -> Compared:
    """파일마다 원본과 백업에서 받아 sha256을 견준다.

    mp3의 원본은 Object Storage, 앨범아트의 원본은 DB다.
    """
    out = Compared()
    got = backup.read(bucket)
    arts = {str(r["art_sha256"]) for r in got.tables["album"]}
    for key in sorted(keys):
        from_backup = hashlib.sha256(got.file(key)).hexdigest()
        if key in arts:
            data = lib.art_by_sha(key)
            here = hashlib.sha256(data).hexdigest() if data is not None else ""
        else:
            here = hashlib.sha256(objects.get(key)).hexdigest()
        out.files += 1
        if not (here == from_backup == key):
            out.different.append(f"파일 {key[:12]}: 지문이 다름")
    return out


def now() -> str:
    """시각 글(UTC)."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
