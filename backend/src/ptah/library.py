"""보관함의 원본(오라클 DB)을 읽고 쓴다(ADR-0013, docs/db/model.md).

- 곡 정보, 가사, 앨범아트, 플레이리스트는 DB에 있다. 완성된 mp3는 Object Storage에 있고,
  DB에는 그 이름(sha256)과 크기만 있다. 소리는 DB에 넣지 않는다.
- 한 번의 일(곡 넣기, 여러 곡 수정, 삭제, 되돌리기)은 한 트랜잭션이다. 하나라도 실패하면
  아무것도 바뀌지 않는다.
- 규칙은 DB가 지킨다(제약, 트리거). 여기서는 DB가 거부한 까닭을 화면에 보일 말로 바꾼다.
- 목록 읽기는 가사와 앨범아트(LOB)를 읽지 않는다.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import oracledb

oracledb.defaults.fetch_lobs = False  # CLOB은 str, BLOB은 bytes로 바로 받는다

KEEP_DAYS = 7
GB = 1_000_000_000
MP3_WARN = 19 * GB  # Object Storage 무료 20GB
MP3_BLOCK = 19_900_000_000
DB_WARN = 18 * GB  # Autonomous DB 무료 20GB
_SINCE = f"SYS_EXTRACT_UTC(SYSTIMESTAMP) - INTERVAL '{KEEP_DAYS}' DAY"

type Connect = Callable[[], oracledb.Connection]


class LibraryProblem(Exception):
    """보관함에서 일을 하지 못했다. 문장은 화면에 그대로 보여도 된다."""


class Refused(LibraryProblem):
    """값이 규칙에 맞지 않아 DB가 거부했다. 아무것도 바뀌지 않았다.

    `detail`은 기록에만 남기고 화면에는 보이지 않는다.
    """

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


class Full(LibraryProblem):
    """mp3를 더 올리면 무료 한도를 넘는다."""


# DB가 거부한 까닭(제약·트리거 이름) → 화면에 보일 말. 위에서부터 먼저 맞는 것
_WHY = [
    ("TRACK_FILE_IDENTITY", "같은 가수와 곡명의 곡이 이미 있어요"),
    ("PLAYLIST_NAME_UNIQUE", "같은 이름의 플레이리스트가 있어요"),
    ("LENGTH_MATCHES_MP3", "적은 길이와 mp3 길이가 1초 이상 달라요"),
    ("TRACK_DURATION", "곡 길이는 30초에서 30분 사이여야 해요"),
    ("TRACK_SOURCE", "출처는 애플이나 벅스여야 해요"),
    ("ALBUM_ART", "앨범아트가 JPEG나 PNG가 아니에요"),
    ("LYRICS_IS_CLEAN", "가사 모양이 규칙에 맞지 않아요"),
    ("LYRICS_NFC", "가사 모양이 규칙에 맞지 않아요"),
    ("INSTRUMENTAL_HAS_NO_LYRICS", "원본 가사가 있는데 다듬은 가사가 비었어요"),
    ("_CLEAN", "이름에 쓸 수 없는 글자(앞뒤 공백, 숨은 공백, 줄 바꿈)가 있어요"),
    ("ORA-01400", "빈칸이 있어요"),
]


def why(e: oracledb.Error) -> str:
    """DB 오류를 화면에 보일 말로 바꾼다."""
    text = str(e).upper()
    for name, message in _WHY:
        if name in text:
            return message
    return "적은 값이 규칙에 맞지 않아 저장하지 않았어요"


def name_key(name: str) -> str:
    """가수+곡명이 겹치는지 볼 때 쓰는 값. DB는 `key = LOWER(key)`만 본다."""
    return name.lower()


@dataclass(frozen=True)
class Mp3:
    """Object Storage에 올리고 확인한 완성본 하나."""

    key: str  # 파일 내용의 sha256. 객체 이름이기도 하다
    size: int
    ms: int
    tags: str  # 태그 값의 지문(finish.fingerprint)
    sound: str  # 소리 데이터의 sha256


@dataclass(frozen=True)
class EditRow:
    """가사 교정 하나."""

    line_no: int
    before: str
    after: str
    applied: bool
    verdict: str | None = None


@dataclass(frozen=True)
class NewSong:
    """다 만든 한 곡. 저장 단계(4단계)가 한 번에 넣는다."""

    title: str
    artist: str
    album: str
    art: bytes
    art_mime: str
    duration_ms: int
    source: str
    lyrics_raw: str | None
    lyrics: str | None
    lyrics_made: str | None
    mp3: Mp3
    edits: Sequence[EditRow] = field(default_factory=tuple)


@dataclass(frozen=True)
class Alias:
    """가수 이름 하나(`alias`)를 어느 표기(`artist`)로 쓸지.

    열쇠는 `artists.alias_key`다.
    """

    key: str
    alias: str
    artist: str


@dataclass(frozen=True)
class Change:
    """여러 곡을 한 번에 고칠 값. None인 칸은 그대로 둔다."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    art: bytes | None = None
    art_mime: str | None = None
    duration_ms: int | None = None
    source: str | None = None
    lyrics_raw: str | None = None
    lyrics: str | None = None
    lyrics_made: str | None = None


@dataclass(frozen=True)
class Undone:
    """되돌린 결과. 이제 아무것도 가리키지 않는 mp3는 지워도 된다."""

    change_set_id: int
    kind: str
    tracks: list[int]
    orphans: list[str]
    already: bool = False  # 이미 되돌린 번호였다. 아무것도 더 하지 않았다


@dataclass(frozen=True)
class Purged:
    """7일이 지나 지운 것."""

    tracks: int
    change_sets: int
    albums: int
    orphans: list[str]  # 지워도 되는 mp3 객체 이름


_SONG_COLUMNS = """t.track_id, t.title, t.artist, a.title AS album, t.album_id,
  TRUNC(t.duration_ms / 1000) AS seconds, t.duration_ms, t.source, a.art_sha256,
  a.art_mime, t.mp3_key, t.mp3_bytes, t.mp3_ms, t.mp3_tags, t.sound_sha256,
  CASE WHEN t.verified_at IS NULL THEN 0 ELSE 1 END AS verified,
  t.created_at, t.updated_at"""

# 앱이 직접 쓸 수 있는 곡의 칸. 지문과 번호는 따로 정해 쓴다
_TRACK_FIELDS = ("title", "artist", "duration_ms", "source", "lyrics_raw", "lyrics")
_CHANGE_COLUMNS = (
    "title, artist, album_id, duration_ms, source, lyrics_raw, lyrics, lyrics_made,"
    " verified_at, mp3_key, mp3_bytes, mp3_ms, mp3_tags, sound_sha256"
)


def _dicts(cur: oracledb.Cursor) -> None:
    names = [str(d.name).lower() for d in cur.description or ()]
    cur.rowfactory = lambda *row: dict(zip(names, row, strict=True))


class Library:
    """오라클 DB 하나에 붙은 보관함. 연결은 `connect`가 만든다."""

    def __init__(self, connect: Connect, schema: str | None = None) -> None:
        self._connect = connect
        self._schema = schema

    @contextmanager
    def _tx(self) -> Iterator[oracledb.Cursor]:
        """한 트랜잭션. 끝나면 커밋하고, 실패하면 되돌린다."""
        conn = self._connect()
        try:
            cur = conn.cursor()
            if self._schema:
                cur.execute(f"ALTER SESSION SET CURRENT_SCHEMA = {self._schema}")
            try:
                yield cur
                conn.commit()
            except oracledb.IntegrityError as e:
                conn.rollback()
                raise Refused(why(e), str(e)) from e
            except oracledb.DatabaseError as e:
                conn.rollback()
                if _is_rule(e):
                    raise Refused(why(e), str(e)) from e
                raise
            except BaseException:
                conn.rollback()
                raise
        finally:
            conn.close()

    def _rows(
        self, sql: str, params: dict[str, object] | None = None
    ) -> list[dict[str, Any]]:
        with self._tx() as cur:
            cur.execute(sql, params or {})
            _dicts(cur)
            return cur.fetchall()

    # ── 읽기
    def status(self) -> dict[str, int]:
        """곡, 앨범, 가수 수와 전체 길이(초). 지운 곡은 세지 않는다."""
        row = self._rows(
            """SELECT COUNT(*) AS songs, COUNT(DISTINCT album_id) AS albums,
              COUNT(DISTINCT artist_key) AS artists,
              NVL(TRUNC(SUM(duration_ms) / 1000), 0) AS seconds,
              COUNT(CASE WHEN verified_at IS NULL THEN 1 END) AS unverified
            FROM track WHERE deleted_at IS NULL"""
        )[0]
        return {k: int(v) for k, v in row.items()}

    def songs(self) -> list[dict[str, Any]]:
        """지우지 않은 곡 전부. 가사와 앨범아트를 읽지 않는다."""
        return self._rows(
            f"""SELECT {_SONG_COLUMNS}
            FROM track t JOIN album a ON a.album_id = t.album_id
            WHERE t.deleted_at IS NULL ORDER BY t.track_id"""
        )

    def song(self, track_id: int) -> dict[str, Any] | None:
        """한 곡과 가사. 지운 곡은 없다."""
        found = self._rows(
            f"""SELECT {_SONG_COLUMNS}, t.lyrics_raw, t.lyrics, t.lyrics_made
            FROM track t JOIN album a ON a.album_id = t.album_id
            WHERE t.track_id = :id AND t.deleted_at IS NULL""",
            {"id": track_id},
        )
        return found[0] if found else None

    def art(self, album_id: int) -> tuple[bytes, str] | None:
        """앨범아트와 형식."""
        found = self._rows(
            "SELECT art, art_mime FROM album WHERE album_id = :id", {"id": album_id}
        )
        return (found[0]["art"], found[0]["art_mime"]) if found else None

    def exists(self, pairs: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
        """(가수, 곡명) 가운데 이미 있는 것. 대소문자를 무시한다."""
        wanted = {(name_key(a), name_key(t)): (a, t) for a, t in pairs}
        if not wanted:
            return set()
        keys = {
            (r["artist_key"], r["title_key"])
            for r in self._rows(
                "SELECT artist_key, title_key FROM track WHERE deleted_at IS NULL"
            )
        }
        return {v for k, v in wanted.items() if k in keys}

    def renew_mp3(self, made: dict[int, tuple[str, Mp3]]) -> None:
        """완성본만 새것으로 바꾼다(한 트랜잭션). 되돌리기 목록에 넣지 않고 도장은 둔다.

        `made`는 곡 번호 → (지금 mp3 이름, 새 mp3). 그사이 mp3가 바뀐 곡이 있으면 거절.
        """
        with self._tx() as cur:
            for track_id, (old, m) in made.items():
                cur.execute(
                    """UPDATE track SET mp3_key = :k, mp3_bytes = :b, mp3_ms = :ms,
                         mp3_tags = :t, sound_sha256 = :s
                       WHERE track_id = :id AND mp3_key = :old
                         AND deleted_at IS NULL""",
                    {
                        "k": m.key,
                        "b": m.size,
                        "ms": m.ms,
                        "t": m.tags,
                        "s": m.sound,
                        "id": track_id,
                        "old": old,
                    },
                )
                if cur.rowcount != 1:
                    raise Refused("그사이 바뀐 곡이 있어요")

    def mp3_keys(self) -> set[str]:
        """어느 곡이나 되돌리기 기록이 가리키는 mp3 이름 전부."""
        return {
            r["k"]
            for r in self._rows(
                "SELECT mp3_key AS k FROM track UNION SELECT mp3_key FROM track_change"
            )
        }

    def track_count(self) -> int:
        """곡 수(지운 곡도). 고아 정리가 DB가 비었는지 본다."""
        return int(self._rows("SELECT COUNT(*) AS n FROM track")[0]["n"])

    def usage(self) -> dict[str, int]:
        """DB에 적힌 mp3의 양(되돌리기용 옛 mp3와 지운 곡 포함).

        용량을 막고 알리는 셈은 이것이 아니라 버킷의 실제 목록이다(`space`).
        """
        row = self._rows(
            """SELECT NVL(SUM(b), 0) AS used, COUNT(*) AS files FROM (
              SELECT mp3_key, MAX(mp3_bytes) AS b FROM (
                SELECT mp3_key, mp3_bytes FROM track
                UNION ALL SELECT mp3_key, mp3_bytes FROM track_change)
              GROUP BY mp3_key)"""
        )[0]
        return {
            "bytes": int(row["used"]),
            "files": int(row["files"]),
            "warn": MP3_WARN,
            "block": MP3_BLOCK,
        }

    # ── 넣기
    def add(self, songs: Sequence[NewSong], aliases: Sequence[Alias] = ()) -> list[int]:
        """한 묶음의 곡을 한 트랜잭션으로 넣고 번호를 돌려준다.

        `aliases`는 이 묶음에서 받은 가수 답이다. 곡과 같은 트랜잭션에 적어,
        저장이 취소되면 답도 남지 않는다(ADR-0015).

        Raises:
            Refused: 한 곡이라도 규칙에 맞지 않는다. 아무것도 넣지 않았다.
        """
        with self._tx() as cur:
            if aliases:
                cur.executemany(
                    """MERGE INTO artist_alias a USING (SELECT :1 AS k, :2 AS alias,
                      :3 AS artist FROM dual) n ON (a.alias_key = n.k)
                    WHEN MATCHED THEN UPDATE SET a.alias = n.alias, a.artist = n.artist
                    WHEN NOT MATCHED THEN INSERT (alias_key, alias, artist)
                      VALUES (n.k, n.alias, n.artist)""",
                    [[a.key, a.alias, a.artist] for a in aliases],
                )
            ids: list[int] = []
            for s in songs:
                album_id = _album(cur, s.album, s.art, s.art_mime)
                out = cur.var(int)
                values = {
                    "album": album_id,
                    "title": s.title,
                    "artist": s.artist,
                    "tkey": name_key(s.title),
                    "akey": name_key(s.artist),
                    "ms": s.duration_ms,
                    "source": s.source,
                    "raw": s.lyrics_raw,
                    "lyrics": s.lyrics,
                    "made": s.lyrics_made,
                    "mp3": s.mp3.key,
                    "size": s.mp3.size,
                    "mp3_ms": s.mp3.ms,
                    "tags": s.mp3.tags,
                    "sound": s.mp3.sound,
                }
                # RAW처럼 오라클 예약어인 이름이 있어 묶는 이름에 v_를 붙인다
                cur.setinputsizes(
                    v_raw=oracledb.DB_TYPE_CLOB, v_lyrics=oracledb.DB_TYPE_CLOB
                )
                cur.execute(
                    """INSERT INTO track (album_id, title, artist,
                      title_key, artist_key, duration_ms, source, lyrics_raw, lyrics,
                      lyrics_made, mp3_key, mp3_bytes, mp3_ms, mp3_tags, sound_sha256)
                    VALUES (:v_album, :v_title, :v_artist, :v_tkey,
                      :v_akey, :v_ms, :v_source, :v_raw, :v_lyrics, :v_made, :v_mp3,
                      :v_size, :v_mp3_ms, :v_tags, :v_sound)
                    RETURNING track_id INTO :v_out""",
                    {f"v_{k}": v for k, v in values.items()} | {"v_out": out},
                )
                track_id = int(out.getvalue()[0])
                _add_edits(cur, track_id, s.edits)
                ids.append(track_id)
            return ids

    # ── 수정, 삭제, 되돌리기
    def edit(
        self,
        track_ids: Sequence[int],
        change: Change,
        mp3s: dict[int, Mp3],
        edits: dict[int, Sequence[EditRow]] | None = None,
        change_set_id: int | None = None,
    ) -> int:
        """여러 곡을 한 번에 고친다. 빈 칸은 그대로 둔다. 되돌리기 번호를 돌려준다.

        `mp3s`는 곡마다 새로 만들어 올린 완성본이다. 모든 곡에 있어야 한다.
        `edits`가 있으면 그 곡의 가사 교정 기록을 바꾼다.

        Raises:
            Refused: 한 곡이라도 규칙에 맞지 않거나 없는 곡이다. 아무것도 바뀌지 않았다.
        """
        ids = sorted(set(track_ids))
        if not ids or set(mp3s) != set(ids):
            raise Refused("고칠 곡과 새 mp3가 맞지 않아요")
        if change.art is not None and change.art_mime is None:
            raise Refused("앨범아트의 형식이 없어요")
        with self._tx() as cur:
            change_set = _change_set(cur, "수정", ids, change_set_id)
            old_artists = _artists_of(cur, ids) if change.artist is not None else set()
            for track_id in ids:
                cur.execute(
                    """SELECT a.title, a.album_id, a.art_mime FROM track t
                    JOIN album a ON a.album_id = t.album_id WHERE t.track_id = :id""",
                    id=track_id,
                )
                album_title, album_id, mime = cur.fetchone()
                if change.album is not None or change.art is not None:
                    if change.art is not None:
                        art, mime = change.art, str(change.art_mime)
                    else:
                        cur.execute(
                            "SELECT art FROM album WHERE album_id = :id", id=album_id
                        )
                        art = cur.fetchone()[0]
                    title = change.album if change.album is not None else album_title
                    album_id = _album(cur, title, art, mime)  # 같은 앨범이면 찾는다
                values: dict[str, object] = {
                    k: getattr(change, k)
                    for k in _TRACK_FIELDS
                    if getattr(change, k) is not None
                }
                if change.lyrics_made is not None:
                    values["lyrics_made"] = change.lyrics_made
                if "title" in values:
                    values["title_key"] = name_key(str(values["title"]))
                if "artist" in values:
                    values["artist_key"] = name_key(str(values["artist"]))
                m = mp3s[track_id]
                values |= {
                    "album_id": album_id,
                    "mp3_key": m.key,
                    "mp3_bytes": m.size,
                    "mp3_ms": m.ms,
                    "mp3_tags": m.tags,
                    "sound_sha256": m.sound,
                }
                sets = ", ".join(f"{k} = :v_{k}" for k in values)
                cur.setinputsizes(
                    **{
                        f"v_{k}": oracledb.DB_TYPE_CLOB
                        for k in ("lyrics_raw", "lyrics")
                        if k in values
                    }
                )
                cur.execute(
                    f"UPDATE track SET {sets} WHERE track_id = :v_track_id"
                    " AND deleted_at IS NULL",
                    {f"v_{k}": v for k, v in {**values, "track_id": track_id}.items()},
                )
                if cur.rowcount != 1:
                    raise Refused("없는 곡이에요")
                if change.lyrics is not None and track_id in _lyrics_changed(
                    cur, change_set
                ):
                    # 옛 교정 기록은 지우지 않고 이 수정에 딸린다(되돌리면 되살린다)
                    cur.execute(
                        "UPDATE lyrics_edit SET change_set_id = :c"
                        " WHERE track_id = :t AND change_set_id IS NULL",
                        c=change_set,
                        t=track_id,
                    )
                if edits and track_id in edits:
                    _add_edits(cur, track_id, edits[track_id])
            if change.artist is not None:
                _follow_aliases(cur, change_set, old_artists, change.artist)
            return change_set

    def delete(self, track_ids: Sequence[int], change_set_id: int | None = None) -> int:
        """곡을 지운다. 7일 동안은 되돌릴 수 있다. 되돌리기 번호를 돌려준다."""
        ids = sorted(set(track_ids))
        with self._tx() as cur:
            change_set = _change_set(cur, "삭제", ids, change_set_id)
            cur.executemany(
                "UPDATE track SET deleted_at = SYS_EXTRACT_UTC(SYSTIMESTAMP)"
                " WHERE track_id = :1 AND deleted_at IS NULL",
                [[i] for i in ids],
            )
            if cur.rowcount != len(ids):  # 문장 전체에서 바뀐 줄 수
                raise Refused("없거나 이미 지운 곡이 있어요")
            return change_set

    def new_change_set_id(self) -> int:
        """커밋 전에 받는 되돌리기 번호. 진행 기록에 먼저 적는다(ADR-0014)."""
        return int(self._rows("SELECT change_set_seq.NEXTVAL AS n FROM dual")[0]["n"])

    def change_set(self, change_set_id: int) -> dict[str, Any] | None:
        """그 번호의 수정이나 삭제가 DB에 있나. 커밋 응답을 잃었을 때 묻는다."""
        found = self._rows(
            "SELECT kind, undone_at FROM change_set WHERE change_set_id = :c",
            {"c": change_set_id},
        )
        return found[0] if found else None

    def tracks_by_mp3(self, keys: Sequence[str]) -> dict[str, int]:
        """이 mp3 이름으로 지금 있는(지우지 않은) 곡의 번호."""
        if not keys:
            return {}
        with self._tx() as cur:
            cur.execute(
                "SELECT mp3_key, track_id FROM track WHERE deleted_at IS NULL"
                " AND mp3_key IN (SELECT COLUMN_VALUE FROM TABLE(:k))",
                k=cur.connection.gettype("SYS.ODCIVARCHAR2LIST").newobject(list(keys)),
            )
            return {str(k).strip(): int(t) for k, t in cur.fetchall()}

    def undo_candidates(self, change_set_id: int) -> list[str]:
        """되돌리면 아무도 안 가리키게 될 수 있는 mp3(그 수정이 만든 지금 mp3)."""
        return [
            str(r["k"])
            for r in self._rows(
                """SELECT t.mp3_key AS k FROM track t JOIN track_change x
                ON x.track_id = t.track_id WHERE x.change_set_id = :c""",
                {"c": change_set_id},
            )
        ]

    def last_change(self) -> dict[str, Any] | None:
        """되돌릴 수 있는 가장 최근의 수정이나 삭제."""
        found = self._rows(
            f"""SELECT c.change_set_id, c.kind, c.changed_at,
              (SELECT COUNT(*) FROM track_change x
               WHERE x.change_set_id = c.change_set_id) AS songs
            FROM change_set c
            WHERE c.undone_at IS NULL
              AND c.changed_at > {_SINCE}
            ORDER BY c.change_set_id DESC FETCH FIRST 1 ROW ONLY"""
        )
        return found[0] if found else None

    def undo(self, change_set_id: int) -> Undone:
        """수정이나 삭제를 되돌린다. 옛 값과 옛 mp3로 그대로 돌아간다.

        이미 되돌린 번호면 아무것도 하지 않고 `already`로 답한다(두 번 보내도 한 번).

        Raises:
            Refused: 7일이 지났거나, 그 곡을 그 뒤에 또 바꿨거나,
                그사이 같은 이름의 곡이 생겼다.
        """
        with self._tx() as cur:
            cur.execute(
                f"""SELECT kind, undone_at FROM change_set WHERE change_set_id = :c
                AND changed_at > {_SINCE}
                FOR UPDATE""",
                c=change_set_id,
            )
            row = cur.fetchone()
            if row is None:
                raise Refused("7일이 지나 되돌릴 수 없어요")
            kind = str(row[0])
            if row[1] is not None:
                return Undone(change_set_id, kind, [], [], already=True)
            cur.execute(
                """SELECT COUNT(*) FROM change_set c WHERE c.change_set_id > :c
                AND c.undone_at IS NULL AND EXISTS (
                  SELECT 1 FROM track_change n JOIN track_change o
                  ON o.track_id = n.track_id
                  WHERE n.change_set_id = c.change_set_id AND o.change_set_id = :c)""",
                c=change_set_id,
            )
            if cur.fetchone()[0]:
                raise Refused("그 뒤에 이 곡을 또 바꿨어요. 나중 것부터 되돌려 주세요")
            cur.execute(
                "SELECT track_id FROM track_change WHERE change_set_id = :c"
                " ORDER BY track_id",
                c=change_set_id,
            )
            ids = [int(r[0]) for r in cur.fetchall()]
            before = _keys(cur, ids)
            try:
                if kind == "삭제":
                    cur.execute(
                        """UPDATE track SET deleted_at = NULL WHERE track_id IN
                        (SELECT track_id FROM track_change WHERE change_set_id = :c)""",
                        c=change_set_id,
                    )
                else:
                    # 가사가 바뀐 곡: 이 수정의 교정 기록을 지우고 옛 기록을 되살린다
                    if changed := sorted(_lyrics_changed(cur, change_set_id)):
                        cur.executemany(
                            "DELETE FROM lyrics_edit WHERE track_id = :1"
                            " AND change_set_id IS NULL",
                            [[t] for t in changed],
                        )
                    _restore(cur, change_set_id)
                    _restore_aliases(cur, change_set_id)
                    cur.execute(
                        "UPDATE lyrics_edit SET change_set_id = NULL"
                        " WHERE change_set_id = :c",
                        c=change_set_id,
                    )
            except oracledb.IntegrityError as e:
                if "TRACK_FILE_IDENTITY" in str(e).upper():
                    raise Refused(_blocked(cur, change_set_id), str(e)) from e
                raise
            cur.execute(
                "UPDATE change_set SET undone_at = SYS_EXTRACT_UTC(SYSTIMESTAMP)"
                " WHERE change_set_id = :c",
                c=change_set_id,
            )
            # 옛 mp3는 다시 곡이 가리킨다. 아무도 가리키지 않게 된 것은 되돌린 새 mp3다
            cur.execute(
                "DELETE FROM track_change WHERE change_set_id = :c", c=change_set_id
            )
            gone = sorted(before - _all_keys(cur))
            return Undone(change_set_id, kind, ids, gone)

    def purge(self) -> Purged:
        """7일이 지난 삭제와 되돌리기 기록, 아무도 가리키지 않는 앨범을 지운다.

        지워도 되는 mp3 이름을 돌려준다.
        Object Storage에서 지우는 것은 부르는 쪽이 한다.
        """
        with self._tx() as cur:
            before = _all_keys(cur)
            # 되돌린 번호도 7일까지 둔다. 다시 보내면 "이미 되돌림"으로 답한다
            cur.execute(
                f"""DELETE FROM change_set WHERE changed_at
                < SYS_EXTRACT_UTC(SYSTIMESTAMP) - INTERVAL '{KEEP_DAYS}' DAY"""
            )
            change_sets = cur.rowcount
            cur.execute(
                f"""DELETE FROM track WHERE deleted_at
                < SYS_EXTRACT_UTC(SYSTIMESTAMP) - INTERVAL '{KEEP_DAYS}' DAY"""
            )
            tracks = cur.rowcount
            cur.execute(
                """DELETE FROM album a WHERE NOT EXISTS
                  (SELECT 1 FROM track t WHERE t.album_id = a.album_id)
                AND NOT EXISTS
                  (SELECT 1 FROM track_change x WHERE x.album_id = a.album_id)"""
            )
            albums = cur.rowcount
            orphans = sorted(before - _all_keys(cur))
            return Purged(tracks, change_sets, albums, orphans)

    def forget(self, track_ids: Sequence[int]) -> list[str]:
        """지운 곡을 7일을 기다리지 않고 완전히 지운다. 시험 곡을 치울 때만 쓴다.

        지워도 되는 mp3 이름을 돌려준다.
        """
        with self._tx() as cur:
            before = _all_keys(cur)
            cur.executemany(
                "DELETE FROM track WHERE track_id = :1", [[i] for i in track_ids]
            )
            cur.execute(
                """DELETE FROM change_set c WHERE NOT EXISTS
                (SELECT 1 FROM track_change x
                 WHERE x.change_set_id = c.change_set_id)"""
            )
            cur.execute(
                """DELETE FROM album a WHERE NOT EXISTS
                  (SELECT 1 FROM track t WHERE t.album_id = a.album_id)
                AND NOT EXISTS
                  (SELECT 1 FROM track_change x WHERE x.album_id = a.album_id)"""
            )
            return sorted(before - _all_keys(cur))

    def verify(self, track_ids: Sequence[int]) -> list[int]:
        """확인 도장을 찍는다. 없는 번호가 하나라도 있으면 아무것도 찍지 않는다.

        Returns:
            없는 번호.
        """
        wanted = sorted(set(track_ids))
        with self._tx() as cur:
            cur.execute(
                "SELECT track_id FROM track WHERE deleted_at IS NULL"
                " AND track_id IN (SELECT COLUMN_VALUE FROM TABLE(:ids))",
                ids=cur.connection.gettype("SYS.ODCINUMBERLIST").newobject(wanted),
            )
            found = {int(r[0]) for r in cur.fetchall()}
            missing = [i for i in wanted if i not in found]
            if not missing:
                cur.executemany(
                    "UPDATE track SET verified_at = SYS_EXTRACT_UTC(SYSTIMESTAMP)"
                    " WHERE track_id = :1",
                    [[i] for i in wanted],
                )
            return missing

    # ── 가사 교정
    def edits_of(self, track_id: int) -> list[dict[str, Any]]:
        """한 곡의 가사 교정."""
        return self._rows(
            """SELECT line_no, before, after, applied, verdict FROM lyrics_edit
            WHERE track_id = :t AND change_set_id IS NULL ORDER BY line_no, before""",
            {"t": track_id},
        )

    def unsure(self) -> list[dict[str, Any]]:
        """판정자가 모름이라고 한 고침과 그 곡."""
        return self._rows(
            """SELECT e.track_id, e.line_no, e.before, e.after,
              t.artist || ' · ' || t.title AS place
            FROM lyrics_edit e JOIN track t ON t.track_id = e.track_id
            WHERE e.applied = 1 AND e.verdict = '모름' AND t.deleted_at IS NULL
              AND e.change_set_id IS NULL
            ORDER BY e.track_id, e.line_no"""
        )

    def set_verdict(
        self, track_id: int, line_no: int, before: str, after: str, verdict: str
    ) -> int:
        """사람이 답한 판정을 적는다. 바꾼 줄 수."""
        with self._tx() as cur:
            cur.execute(
                """UPDATE lyrics_edit SET verdict = :v WHERE track_id = :t
                AND line_no = :n AND before = :b AND after = :a AND applied = 1
                AND change_set_id IS NULL""",
                v=verdict,
                t=track_id,
                n=line_no,
                b=before,
                a=after,
            )
            return cur.rowcount

    def keep_words(self) -> list[str]:
        """늘 이 모양 그대로 둘 말."""
        return [
            r["word"] for r in self._rows("SELECT word FROM lyrics_keep ORDER BY word")
        ]

    def keep(self, word: str) -> None:
        """이 말을 이 모양 그대로 둔다. 띄어쓰기만 다른 옛 말은 지운다."""
        with self._tx() as cur:
            cur.execute(
                "DELETE FROM lyrics_keep WHERE REPLACE(word, ' ') = REPLACE(:w, ' ')",
                w=word,
            )
            cur.execute("INSERT INTO lyrics_keep (word) VALUES (:w)", w=word)

    # ── 플레이리스트
    def playlists(self) -> list[dict[str, Any]]:
        """플레이리스트와 곡 번호(차례대로). 지운 곡은 숨긴다."""
        lists = self._rows(
            "SELECT playlist_id, name FROM playlist ORDER BY name, playlist_id"
        )
        rows = self._rows(
            """SELECT p.playlist_id, p.track_id FROM playlist_track p
            JOIN track t ON t.track_id = p.track_id
            WHERE t.deleted_at IS NULL ORDER BY p.playlist_id, p.position"""
        )
        tracks: dict[int, list[int]] = {}
        for r in rows:
            tracks.setdefault(r["playlist_id"], []).append(r["track_id"])
        return [{**p, "tracks": tracks.get(p["playlist_id"], [])} for p in lists]

    def new_playlist(self, name: str) -> int:
        """플레이리스트를 만들고 번호를 돌려준다."""
        with self._tx() as cur:
            out = cur.var(int)
            cur.execute(
                "INSERT INTO playlist (name) VALUES (:n) RETURNING playlist_id INTO :o",
                n=name,
                o=out,
            )
            return int(out.getvalue()[0])

    def rename_playlist(self, playlist_id: int, name: str) -> None:
        """이름을 바꾼다."""
        with self._tx() as cur:
            cur.execute(
                "UPDATE playlist SET name = :n WHERE playlist_id = :p",
                n=name,
                p=playlist_id,
            )
            if cur.rowcount != 1:
                raise Refused("없는 플레이리스트예요")

    def drop_playlist(self, playlist_id: int) -> None:
        """플레이리스트를 지운다. 곡은 그대로다."""
        with self._tx() as cur:
            cur.execute("DELETE FROM playlist WHERE playlist_id = :p", p=playlist_id)

    def set_playlist(self, playlist_id: int, track_ids: Sequence[int]) -> None:
        """플레이리스트의 곡과 차례를 이 목록으로 맞춘다.

        담기, 순서 바꾸기, 제외가 모두 이것이다.

        목록에 없는 숨은 곡(지운 곡)은 맨 뒤에 그대로 둔다. 되돌리면 다시 보인다.
        """
        if len(set(track_ids)) != len(track_ids):
            raise Refused("같은 곡을 두 번 담을 수 없어요")
        with self._tx() as cur:
            cur.execute(
                "SELECT 1 FROM playlist WHERE playlist_id = :p FOR UPDATE",
                p=playlist_id,
            )
            if cur.fetchone() is None:
                raise Refused("없는 플레이리스트예요")
            cur.execute(
                """SELECT p.track_id FROM playlist_track p
                JOIN track t ON t.track_id = p.track_id
                WHERE p.playlist_id = :p AND t.deleted_at IS NOT NULL
                ORDER BY p.position""",
                p=playlist_id,
            )
            hidden = [int(r[0]) for r in cur.fetchall() if r[0] not in track_ids]
            cur.execute(
                "DELETE FROM playlist_track WHERE playlist_id = :p", p=playlist_id
            )
            order = [*track_ids, *hidden]
            cur.executemany(
                "INSERT INTO playlist_track (playlist_id, track_id, position)"
                " VALUES (:1, :2, :3)",
                [[playlist_id, t, i] for i, t in enumerate(order, 1)],
            )

    # ── 백업
    def dump(self) -> dict[str, list[dict[str, Any]]]:
        """백업할 표 전부. 앨범아트는 지문만 담는다(파일은 따로 백업한다)."""
        tables = {
            "album": "SELECT album_id, title, art_mime, art_sha256 FROM album"
            " ORDER BY album_id",
            "track": "SELECT * FROM track ORDER BY track_id",
            "playlist": "SELECT * FROM playlist ORDER BY playlist_id",
            "playlist_track": "SELECT * FROM playlist_track"
            " ORDER BY playlist_id, position",
            "lyrics_edit": "SELECT * FROM lyrics_edit ORDER BY edit_id",
            "lyrics_keep": "SELECT * FROM lyrics_keep ORDER BY word",
            "change_set": "SELECT * FROM change_set ORDER BY change_set_id",
            "track_change": "SELECT * FROM track_change"
            " ORDER BY change_set_id, track_id",
            "artist_alias": "SELECT * FROM artist_alias ORDER BY alias_key",
            "artist_alias_change": "SELECT * FROM artist_alias_change"
            " ORDER BY change_set_id, alias_key",
        }
        for attempt in range(10):
            try:
                with self._tx() as cur:
                    cur.execute("SET TRANSACTION READ ONLY")  # 모든 표를 같은 때로
                    out: dict[str, list[dict[str, Any]]] = {}
                    for name, sql in tables.items():
                        cur.execute(sql)
                        _dicts(cur)
                        out[name] = cur.fetchall()
                    return out
            except oracledb.DatabaseError as e:
                # 표 정의가 막 바뀌면(복원 직후) 읽기 전용 스냅숏이 잠시 실패한다
                if "ORA-01466" not in str(e) or attempt == 9:
                    raise
                time.sleep(1)
        raise AssertionError

    def art_by_sha(self, sha: str) -> bytes | None:
        """지문으로 앨범아트를 찾는다(백업용)."""
        found = self._rows(
            "SELECT art FROM album WHERE art_sha256 = :s FETCH FIRST 1 ROW ONLY",
            {"s": sha},
        )
        return found[0]["art"] if found else None

    def aliases(self) -> dict[str, Alias]:
        """별칭 표 전부. 노래 추가 표를 열 때 한 번에 읽어 메모리에서 쓴다."""
        rows = self._rows("SELECT alias_key, alias, artist FROM artist_alias")
        return {
            str(r["alias_key"]): Alias(str(r["alias_key"]), r["alias"], r["artist"])
            for r in rows
        }

    def db_bytes(self) -> int:
        """이 스키마의 표와 색인이 쓰는 양."""
        row = self._rows("SELECT ptah_bytes() AS b FROM dual")
        return int(row[0]["b"])


def _is_rule(e: oracledb.DatabaseError) -> bool:
    """규칙 위반(체크 제약, 트리거의 RAISE_APPLICATION_ERROR, 빈칸)인가."""
    text = str(e)
    return bool(re.search(r"ORA-(02290|01400|2000\d|2001\d|02091)", text))


def _album(cur: oracledb.Cursor, title: str, art: bytes, mime: str) -> int:
    """같은 이름과 같은 그림의 앨범을 찾거나 새로 만든다. 앨범 행은 고치지 않는다."""
    import hashlib

    sha = hashlib.sha256(art).hexdigest()
    cur.execute(
        "SELECT album_id FROM album WHERE title = :t AND art_sha256 = :s",
        t=title,
        s=sha,
    )
    row = cur.fetchone()
    if row:
        return int(row[0])
    out = cur.var(int)
    cur.setinputsizes(art=oracledb.DB_TYPE_BLOB)
    cur.execute(
        """INSERT INTO album (title, art, art_mime, art_sha256)
        VALUES (:title, :art, :mime, :sha) RETURNING album_id INTO :o""",
        title=title,
        art=art,
        mime=mime,
        sha=sha,
        o=out,
    )
    return int(out.getvalue()[0])


def _add_edits(cur: oracledb.Cursor, track_id: int, edits: Sequence[EditRow]) -> None:
    if not edits:
        return
    cur.executemany(
        """INSERT INTO lyrics_edit (track_id, line_no, before, after, applied, verdict)
        VALUES (:1, :2, :3, :4, :5, :6)""",
        [
            [track_id, e.line_no, e.before, e.after, 1 if e.applied else 0, e.verdict]
            for e in edits
        ],
    )


def _change_set(
    cur: oracledb.Cursor, kind: str, ids: Sequence[int], change_set_id: int | None
) -> int:
    """바뀌기 전 값을 적는다. 번호를 미리 받았으면 그 번호로 적는다."""
    out = cur.var(int)
    cur.execute(
        "INSERT INTO change_set (change_set_id, kind)"
        " VALUES (NVL(:c, change_set_seq.NEXTVAL), :k)"
        " RETURNING change_set_id INTO :o",
        c=change_set_id,
        k=kind,
        o=out,
    )
    change_set = int(out.getvalue()[0])
    cur.executemany(
        f"""INSERT INTO track_change (change_set_id, track_id, {_CHANGE_COLUMNS})
        SELECT :1, track_id, {_CHANGE_COLUMNS} FROM track
        WHERE track_id = :2 AND deleted_at IS NULL""",
        [[change_set, i] for i in ids],
    )
    if cur.rowcount != len(
        ids
    ):  # 줄마다 수(arraydmlrowcounts)는 문장 캐시와 맞지 않는다
        raise Refused("없거나 이미 지운 곡이 있어요")
    return change_set


def _restore(cur: oracledb.Cursor, change_set_id: int) -> None:
    """곡을 바뀌기 전 값으로 돌린다. 열쇠는 파이썬 규칙(str.lower)으로 다시 만든다."""
    cur.execute(
        f"SELECT track_id, {_CHANGE_COLUMNS} FROM track_change"
        " WHERE change_set_id = :c",
        c=change_set_id,
    )
    _dicts(cur)
    rows = cur.fetchall()
    columns = [c.strip() for c in _CHANGE_COLUMNS.split(",")]
    sets = ", ".join(f"{c} = :v_{c}" for c in columns)
    for row in rows:
        cur.setinputsizes(  # 시각을 그냥 넘기면 DATE로 묶여 1초 아래가 사라진다
            v_lyrics_raw=oracledb.DB_TYPE_CLOB,
            v_lyrics=oracledb.DB_TYPE_CLOB,
            v_verified_at=oracledb.DB_TYPE_TIMESTAMP,
        )
        cur.execute(
            f"UPDATE track SET {sets}, title_key = :v_tkey, artist_key = :v_akey"
            " WHERE track_id = :v_track_id",
            {
                **{f"v_{c}": row[c] for c in columns},
                "v_tkey": name_key(row["title"]),
                "v_akey": name_key(row["artist"]),
                "v_track_id": row["track_id"],
            },
        )


def _lyrics_changed(cur: oracledb.Cursor, change_set_id: int) -> set[int]:
    """그 수정 전 가사(`track_change`)와 지금 가사가 다른 곡."""
    cur.execute(
        """SELECT x.track_id, x.lyrics, t.lyrics FROM track_change x
        JOIN track t ON t.track_id = x.track_id WHERE x.change_set_id = :c""",
        c=change_set_id,
    )
    return {int(t) for t, old, now in cur.fetchall() if (old or "") != (now or "")}


def _blocked(cur: oracledb.Cursor, change_set_id: int) -> str:
    cur.execute(
        """SELECT x.artist, x.title FROM track_change x
        WHERE x.change_set_id = :c AND EXISTS (
          SELECT 1 FROM track t WHERE t.deleted_at IS NULL
          AND t.track_id <> x.track_id
          AND t.artist_key = LOWER(x.artist) AND t.title_key = LOWER(x.title))
        FETCH FIRST 1 ROW ONLY""",
        c=change_set_id,
    )
    row = cur.fetchone()
    name = f": {row[0]} - {row[1]}" if row else ""
    return f"같은 이름의 곡이 이미 있어 되돌리지 못해요{name}"


def _artists_of(cur: oracledb.Cursor, ids: Sequence[int]) -> set[str]:
    cur.execute(
        "SELECT DISTINCT artist FROM track WHERE track_id IN (SELECT COLUMN_VALUE FROM"
        " TABLE(SYS.ODCINUMBERLIST(" + ", ".join(str(int(i)) for i in ids) + ")))"
    )
    return {str(r[0]) for r in cur.fetchall()}


def _follow_aliases(
    cur: oracledb.Cursor, change_set: int, old: set[str], new: str
) -> None:
    """가수 한 명의 표기를 고쳐 옛 표기가 보관함에 하나도 남지 않으면 별칭도 따른다.

    고치기 전과 뒤의 사람 수가 같을 때 자리마다 견준다. 옛 쓸 이름은 되돌리려고
    `artist_alias_change`에 남긴다(ADR-0015).
    """
    from .artists import people

    after = people(new)
    moves: dict[str, str | None] = {}
    for artist in old:
        before = people(artist)
        if len(before) != len(after):
            continue
        for a, b in zip(before, after, strict=True):
            if a != b:
                moves[a] = (
                    b if moves.get(a, b) == b else None
                )  # 둘로 갈리면 두지 않는다
    if not moves:
        return
    cur.execute("SELECT artist FROM track WHERE deleted_at IS NULL")
    left = {p for (artist,) in cur.fetchall() for p in people(str(artist))}
    for a, b in moves.items():
        if b is None or a in left:
            continue
        cur.execute(
            """INSERT INTO artist_alias_change (change_set_id, alias_key, artist)
            SELECT :c, alias_key, artist FROM artist_alias WHERE artist = :a""",
            c=change_set,
            a=a,
        )
        cur.execute("UPDATE artist_alias SET artist = :b WHERE artist = :a", a=a, b=b)


def _restore_aliases(cur: oracledb.Cursor, change_set_id: int) -> None:
    """그 수정이 바꾼 별칭의 쓸 이름을 옛 값으로 돌린다."""
    cur.execute(
        """MERGE INTO artist_alias a USING (SELECT alias_key, artist
          FROM artist_alias_change WHERE change_set_id = :c) o
        ON (a.alias_key = o.alias_key)
        WHEN MATCHED THEN UPDATE SET a.artist = o.artist""",
        c=change_set_id,
    )
    cur.execute(
        "DELETE FROM artist_alias_change WHERE change_set_id = :c", c=change_set_id
    )


def _keys(cur: oracledb.Cursor, ids: Sequence[int]) -> set[str]:
    if not ids:
        return set()
    cur.execute(
        "SELECT mp3_key FROM track WHERE track_id IN (SELECT COLUMN_VALUE FROM"
        " TABLE(SYS.ODCINUMBERLIST(" + ", ".join(str(int(i)) for i in ids) + ")))"
    )
    return {r[0] for r in cur.fetchall()}


def _all_keys(cur: oracledb.Cursor) -> set[str]:
    cur.execute("SELECT mp3_key FROM track UNION SELECT mp3_key FROM track_change")
    return {r[0] for r in cur.fetchall()}


def stamp(value: datetime | None) -> str | None:
    """시각을 화면에 보일 ISO 글로(UTC)."""
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None
