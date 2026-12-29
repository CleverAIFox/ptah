"""표가 지키는 것(docs/db/model.md 「물리」).

D1 때의 시험 사례를 그대로 옮겨 같은 까닭으로 막히는지 본다.

막는 것마다 앱 사용자 연결로 DB에 바로 넣어 본다. 앱을 거치지 않아도 막혀야 한다.
"""

from __future__ import annotations

import hashlib
import threading
import unicodedata
from collections.abc import Callable
from datetime import datetime
from typing import cast

import oracledb
import pytest

from .conftest import APP, DSN, OWNER, PASSWORD


def nfd(s: str) -> str:
    return unicodedata.normalize("NFD", s)


JPEG = b"\xff\xd8\xff\xe0" + b"jpeg" * 8
PNG = b"\x89PNG\r\n\x1a\n" + b"png!" * 8
GIF = b"GIF89a" + b"gif!" * 8
HEX = "0123456789abcdef" * 4

BAD_NAMES = [
    " 앞",
    "뒤 ",
    "줄\n바꿈",
    "탭\t",
    "숨은\u00a0공백",
    "숨은\u200b공백",
    "\ufeff표시",
    "줄\u2028구분",
    "지움\u007f",
    nfd("자모"),
    nfd("Zoé"),  # 라틴 문자 NFD도 DB가 막는다(D1 때는 Worker 몫이었다)
]


def why(fn: Callable[[], object]) -> str:
    """실패하면 오라클 오류 문장, 되면 빈 문자열."""
    try:
        fn()
    except oracledb.Error as e:
        return str(e)
    return ""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Lib:
    """지어낸 곡을 DB에 바로 넣는 도우미."""

    def __init__(self, conn: oracledb.Connection) -> None:
        self.conn = conn
        self.cur = conn.cursor()

    def album(
        self, title: str = "앨범", art: bytes = JPEG, mime: str = "image/jpeg"
    ) -> int:
        out = self.cur.var(int)
        self.cur.execute(
            "INSERT INTO album (title, art, art_mime, art_sha256)"
            " VALUES (:1, :2, :3, :4) RETURNING album_id INTO :5",
            [title, art, mime, sha(art), out],
        )
        return cast(int, out.getvalue()[0])

    def track(self, **over: object) -> int:
        n = over.pop("track_id", None)  # 없으면 자동 번호
        album = over.pop("album_id", None) or self._album()
        title = str(over.pop("title", "곡"))
        artist = str(over.pop("artist", "가수"))
        v: dict[str, object] = {
            **({"track_id": n} if n is not None else {}),
            "album_id": album,
            "title": title,
            "artist": artist,
            "title_key": title.lower(),
            "artist_key": artist.lower(),
            "duration_ms": 180000,
            "source": "애플",
            "lyrics_raw": "가사",
            "lyrics": "가사",
            "mp3_key": HEX,
            "mp3_bytes": 1000,
            "mp3_ms": 180000,
            "mp3_tags": HEX,
            "sound_sha256": HEX,
            **over,
        }
        cols = ", ".join(v)
        marks = ", ".join(f":{k}" for k in v)
        out = self.cur.var(int)
        self.cur.execute(
            f"INSERT INTO track ({cols}) VALUES ({marks}) RETURNING track_id INTO :o",
            {**v, "o": out},
        )
        return cast(int, out.getvalue()[0])

    def _album(self) -> int:
        self.cur.execute("SELECT album_id FROM album WHERE title = '앨범'")
        row = self.cur.fetchone()
        return row[0] if row else self.album()

    def scalar(self, sql: str, **params: object) -> object:
        self.cur.execute(sql, params)
        return self.cur.fetchone()[0]


@pytest.fixture
def lib(ora: oracledb.Connection) -> Lib:
    return Lib(ora)


# ── 1. 이름 칸
@pytest.mark.parametrize("bad", BAD_NAMES)
@pytest.mark.parametrize(
    ("where", "constraint"),
    [
        ("title", "TRACK_TITLE_CLEAN"),
        ("artist", "TRACK_ARTIST_CLEAN"),
        ("album", "ALBUM_TITLE_CLEAN"),
    ],
)
def test_names_refuse(lib: Lib, bad: str, where: str, constraint: str) -> None:
    if where == "album":
        assert constraint in why(lambda: lib.album(bad))
    else:
        assert constraint in why(lambda: lib.track(**{where: bad}))


@pytest.mark.parametrize("bad", BAD_NAMES)
def test_keep_and_playlist_names_refuse(lib: Lib, bad: str) -> None:
    assert "LYRICS_KEEP_CLEAN" in why(
        lambda: lib.cur.execute("INSERT INTO lyrics_keep VALUES (:1)", [bad])
    )
    assert "PLAYLIST_NAME_CLEAN" in why(
        lambda: lib.cur.execute("INSERT INTO playlist (name) VALUES (:1)", [bad])
    )


def test_empty_name_is_null_and_refused(lib: Lib) -> None:
    assert "ORA-01400" in why(
        lambda: lib.track(title="")
    )  # 오라클은 빈 글을 NULL로 본다


def test_clean_names_go_in(lib: Lib) -> None:
    lib.album("말랑 (Feat. 토끼구름) - Single")
    lib.track(artist="ORBU & 바위새", title="Zoé")
    assert lib.scalar("SELECT COUNT(*) FROM track") == 1


def test_names_checked_on_update_too(lib: Lib) -> None:
    lib.track()
    assert "TRACK_TITLE_CLEAN" in why(
        lambda: lib.cur.execute("UPDATE track SET title = '뒤 '")
    )


# ── 2. 가사
BAD_LYRICS = [
    "가\r\n나",
    "가\t나",
    "가\u00a0나",
    "가\u200b나",
    " 가",
    "가 ",
    "가 \n나",
    "가\n 나",
    "가  나",
    "가\n\n\n나",
    "\n가",
    "가\n",
    nfd("가사"),
]


@pytest.mark.parametrize("lyrics", BAD_LYRICS)
def test_lyrics_refuse(lib: Lib, lyrics: str) -> None:
    got = why(lambda: lib.track(lyrics_raw=lyrics, lyrics=lyrics))
    assert "LYRICS_IS_CLEAN" in got or "lyrics_nfc" in got


def test_lyrics_nfd_latin_refused_by_trigger(lib: Lib) -> None:
    assert "lyrics_nfc" in why(lambda: lib.track(lyrics=nfd("café")))


@pytest.mark.parametrize("at", [3990, 3995, 3998, 3999, 4000, 4001, 7999, 8000, 40000])
def test_long_lyrics_nfd_found_at_any_place(lib: Lib, at: int) -> None:
    """4,000자 조각의 경계에 걸쳐도 분해된 글자를 찾는다."""
    head = "가" * at
    bad = head + nfd("한") + "나" * 50
    ok = head + "한" + "나" * 50
    assert "lyrics_nfc" in why(
        lambda: lib.track(title=f"나쁨{at}", lyrics_raw="x", lyrics=bad)
    )
    lib.track(title=f"좋음{at}", lyrics_raw="x", lyrics=ok)


def test_clean_lyrics_go_in(lib: Lib) -> None:
    lib.track(lyrics_raw="가 나\n\n다", lyrics="가 나\n\n다")
    long = "\n".join(["노래 한 줄"] * 3000)  # 4,000바이트를 넘는 가사(CLOB)
    lib.track(title="긴 곡", lyrics_raw=long, lyrics=long)
    assert lib.scalar("SELECT COUNT(*) FROM track") == 2


# ── 3. 연주곡
def test_instrumental(lib: Lib) -> None:
    lib.track(title="하나", lyrics_raw=None, lyrics=None)
    lib.track(title="둘", lyrics_raw=" \n\t\r", lyrics=None)
    assert "INSTRUMENTAL_HAS_NO_LYRICS" in why(
        lambda: lib.track(title="셋", lyrics_raw="가사", lyrics=None)
    )


# ── 4. 가수+곡명은 대소문자를 무시하고 하나(지우지 않은 곡만)
@pytest.mark.parametrize(
    ("a1", "t1", "a2", "t2"),
    [
        ("Tokki", "말랑", "tokki", "말랑"),
        ("바위새", "Love", "바위새", "LOVE"),
        ("Zoé", "Nimbo", "ZOÉ", "nimbo"),
        ("가수", "곡", "가수", "곡"),
    ],
)
def test_one_song_per_name(lib: Lib, a1: str, t1: str, a2: str, t2: str) -> None:
    lib.track(artist=a1, title=t1)
    assert "TRACK_FILE_IDENTITY" in why(lambda: lib.track(artist=a2, title=t2))


def test_same_artist_other_title_ok(lib: Lib) -> None:
    lib.track(title="말랑")
    lib.track(title="말랑은")


def test_deleted_song_name_can_return(lib: Lib) -> None:
    lib.track(title="말랑")
    lib.cur.execute("UPDATE track SET deleted_at = SYS_EXTRACT_UTC(SYSTIMESTAMP)")
    lib.track(title="말랑")
    assert lib.scalar("SELECT COUNT(*) FROM track") == 2


def test_key_with_capitals_refused(lib: Lib) -> None:
    assert "TRACK_TITLE_KEY" in why(lambda: lib.track(title="Love", title_key="Love"))


# ── 5. 길이, 출처, 판정, 지문
@pytest.mark.parametrize(
    ("ms", "ok"), [(29999, False), (30000, True), (1800000, True), (1800001, False)]
)
def test_duration_range(lib: Lib, ms: int, ok: bool) -> None:
    got = why(lambda: lib.track(duration_ms=ms, mp3_ms=ms))
    assert (got == "") is ok
    if not ok:
        assert "TRACK_DURATION" in got


def test_source(lib: Lib) -> None:
    lib.track(source="벅스")
    assert "TRACK_SOURCE" in why(lambda: lib.track(title="둘", source="멜론"))


@pytest.mark.parametrize(
    ("gap", "ok"), [(0, True), (999, True), (-999, True), (1000, False), (-1000, False)]
)
def test_length_matches_mp3(lib: Lib, gap: int, ok: bool) -> None:
    got = why(lambda: lib.track(duration_ms=263000, mp3_ms=263000 + gap))
    assert (got == "") is ok
    if not ok:
        assert "LENGTH_MATCHES_MP3" in got


def test_length_rule_on_update(lib: Lib) -> None:
    lib.track()
    assert "LENGTH_MATCHES_MP3" in why(
        lambda: lib.cur.execute("UPDATE track SET duration_ms = duration_ms + 1000")
    )


@pytest.mark.parametrize("column", ["mp3_key", "mp3_tags", "sound_sha256"])
def test_fingerprints_are_hex(lib: Lib, column: str) -> None:
    assert "ORA-02290" in why(lambda: lib.track(**{column: "X" * 64}))


def test_verdict(lib: Lib) -> None:
    t = lib.track()
    ins = (
        "INSERT INTO lyrics_edit (track_id, line_no, before, after, applied, verdict)"
        " VALUES (:1, 1, '웬지', '왠지', 1, :2)"
    )
    for ok in ("맞음", "틀림", "모름", "규칙", None):
        lib.cur.execute(ins, [t, ok])
    assert "LYRICS_EDIT_VERDICT" in why(lambda: lib.cur.execute(ins, [t, "아마"]))


# ── 6. 앨범아트
def test_art_must_match_its_type(lib: Lib) -> None:
    lib.album("가", JPEG, "image/jpeg")
    lib.album("나", PNG, "image/png")
    assert "album_art" in why(lambda: lib.album("다", GIF, "image/jpeg"))
    assert "album_art" in why(lambda: lib.album("라", PNG, "image/jpeg"))
    # 행 트리거가 CHECK보다 먼저 돈다. 어느 쪽이든 DB가 막는다
    got = why(lambda: lib.album("마", GIF, "image/gif"))
    assert "ALBUM_ART_MIME" in got or "album_art" in got


def test_album_identity(lib: Lib) -> None:
    lib.album("앨범", JPEG)
    lib.album("앨범", JPEG + b"x")  # 같은 이름, 다른 그림은 다른 앨범
    assert "ALBUM_IDENTITY" in why(lambda: lib.album("앨범", JPEG))


# ── 7. 외래 키
def test_foreign_keys(lib: Lib) -> None:
    assert "ORA-02291" in why(lambda: lib.track(album_id=99))
    t = lib.track()
    assert "ORA-02292" in why(lambda: lib.cur.execute("DELETE FROM album"))
    lib.cur.execute("INSERT INTO playlist (name) VALUES ('밤')")
    lib.cur.execute(
        "INSERT INTO playlist_track SELECT playlist_id, :1, 1 FROM playlist", [t]
    )
    lib.cur.execute(
        "INSERT INTO lyrics_edit (track_id, line_no, before, after, applied)"
        " VALUES (:1, 1, 'a', 'b', 1)",
        [t],
    )
    lib.cur.execute("DELETE FROM track")
    assert lib.scalar("SELECT COUNT(*) FROM playlist_track") == 0
    assert lib.scalar("SELECT COUNT(*) FROM lyrics_edit") == 0


# ── 8. 확인 도장과 고친 때
def test_stamp_cleared_when_name_changes(lib: Lib) -> None:
    lib.track()
    lib.cur.execute("UPDATE track SET verified_at = SYS_EXTRACT_UTC(SYSTIMESTAMP)")
    before = lib.scalar("SELECT updated_at FROM track")
    lib.cur.execute("UPDATE track SET lyrics = '다른 가사'")
    assert (
        lib.scalar("SELECT verified_at FROM track") is not None
    )  # 가사만 바뀌면 도장은 그대로
    after = lib.scalar("SELECT updated_at FROM track")
    assert isinstance(before, datetime) and isinstance(after, datetime)
    assert after > before
    for change in (
        "title = '새 곡'",
        "artist = '새 가수'",
        "source = '벅스'",
        "duration_ms = 180001",
    ):
        lib.cur.execute("UPDATE track SET verified_at = SYS_EXTRACT_UTC(SYSTIMESTAMP)")
        lib.cur.execute(f"UPDATE track SET {change}")
        assert lib.scalar("SELECT verified_at FROM track") is None, change


# ── 9. 번호
def test_numbers_are_automatic_and_never_reused(lib: Lib) -> None:
    """곡 번호는 자동이고, 지운 번호를 다시 쓰지 않는다(ADR-0014)."""
    ids = [lib.track(title=f"곡{i}") for i in range(3)]
    lib.cur.execute("DELETE FROM track WHERE track_id = :1", [ids[-1]])
    again = lib.track(title="다시")
    assert again > ids[-1]
    assert "track_number_fixed" in why(
        lambda: lib.cur.execute(
            "UPDATE track SET track_id = 999 WHERE track_id = :1", [again]
        )
    )
    assert "album_number_fixed" in why(
        lambda: lib.cur.execute("UPDATE album SET album_id = album_id + 100")
    )
    for gone in ("free_track_id", "free_album_id", "batch"):
        assert (
            lib.scalar(
                "SELECT COUNT(*) FROM user_objects WHERE object_name = UPPER(:n)",
                n=gone,
            )
            == 0
        )


def test_moved_numbers_stay_and_next_number_does_not_clash(
    lib: Lib, oracle_owner: oracledb.Connection
) -> None:
    """옮기거나 되살린 번호는 그대로 두고, 다음 자동 번호는 그 뒤부터다."""
    from ptah.archive import follow_numbers

    lib.track(track_id=50_000, title="옮긴 곡")
    lib.cur.execute(
        "INSERT INTO change_set (change_set_id, kind) VALUES (40000, '수정')"
    )
    lib.conn.commit()
    follow_numbers(oracle_owner.cursor())  # 표 주인만 DDL을 한다
    assert lib.track(title="새 곡") > 50_000
    assert cast(int, lib.scalar("SELECT change_set_seq.NEXTVAL FROM dual")) > 40_000


def test_many_rows_at_once(lib: Lib) -> None:
    album = lib.album()
    rows = [
        [
            i,
            album,
            f"곡{i}",
            "가수",
            f"곡{i}",
            "가수",
            180000,
            "애플",
            "가사",
            "가사",
            HEX,
            1,
            180000,
            HEX,
            HEX,
        ]
        for i in (1, 2, 3)
    ]
    sql = (
        "INSERT INTO track (track_id, album_id, title, artist, title_key,"
        " artist_key, duration_ms, source, lyrics_raw, lyrics, mp3_key, mp3_bytes,"
        " mp3_ms, mp3_tags, sound_sha256)"
        " VALUES (:1, :2, :3, :4, :5, :6, :7, :8, :9, :10, :11, :12, :13, :14, :15)"
    )
    lib.cur.executemany(sql, rows)
    assert lib.scalar("SELECT COUNT(*) FROM track") == 3
    lib.cur.execute(
        "INSERT INTO track (track_id, album_id, title, artist, title_key,"
        " artist_key, duration_ms, source, mp3_key, mp3_bytes, mp3_ms, mp3_tags,"
        " sound_sha256)"
        " SELECT 3 + LEVEL, :a, '묶음' || LEVEL, '가수', '묶음' || LEVEL, '가수',"
        " 180000, '애플', :h, 1, 180000, :h, :h"
        " FROM dual CONNECT BY LEVEL <= 2",
        a=album,
        h=HEX,
    )
    assert lib.scalar("SELECT MAX(track_id) FROM track") == 5


def test_two_connections_never_share_a_number(
    lib: Lib, ora: oracledb.Connection
) -> None:
    lib.album()
    ora.commit()
    results: list[str] = []

    def add(tag: str) -> None:
        conn = oracledb.connect(user=APP, password=PASSWORD, dsn=DSN)
        conn.cursor().execute(f"ALTER SESSION SET CURRENT_SCHEMA = {OWNER}")
        other = Lib(conn)
        try:
            other.track(title=tag)
            conn.commit()
            results.append("ok")
        except oracledb.Error as e:
            results.append(str(e)[:9])
        finally:
            conn.close()

    threads = [threading.Thread(target=add, args=(t,)) for t in ("가", "나")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    lib.cur.execute("SELECT track_id FROM track")
    ids = [r[0] for r in lib.cur.fetchall()]
    assert len(ids) == len(set(ids))
    assert results == ["ok", "ok"]  # 자동 번호라 겹치지 않는다


# ── 10. 플레이리스트
def test_playlist_order(lib: Lib, ora: oracledb.Connection) -> None:
    a, b = lib.track(title="가"), lib.track(title="나")
    lib.cur.execute("INSERT INTO playlist (name) VALUES ('밤')")
    p = lib.scalar("SELECT playlist_id FROM playlist")
    lib.cur.executemany(
        "INSERT INTO playlist_track VALUES (:1, :2, :3)", [[p, a, 1], [p, b, 2]]
    )
    ora.commit()
    lib.cur.execute(
        "UPDATE playlist_track SET position = 3 - position"
    )  # 맞바꿈: 중간에 겹친다
    ora.commit()
    lib.cur.execute("UPDATE playlist_track SET position = 1")
    assert "ORA-02091" in why(ora.commit)  # 커밋 때 겹치면 막는다
    assert "PLAYLIST_NAME_UNIQUE" in why(
        lambda: lib.cur.execute("INSERT INTO playlist (name) VALUES ('밤')")
    )


# ── 11. 되돌리기 기록
def test_change_sets(lib: Lib) -> None:
    t = lib.track()
    assert "CHANGE_SET_KIND" in why(
        lambda: lib.cur.execute("INSERT INTO change_set (kind) VALUES ('이동')")
    )
    out = lib.cur.var(int)
    lib.cur.execute(
        "INSERT INTO change_set (kind) VALUES ('수정') RETURNING change_set_id INTO :o",
        o=out,
    )
    cs = out.getvalue()[0]
    lib.cur.execute(
        "INSERT INTO track_change (change_set_id, track_id, title, artist, album_id,"
        " duration_ms, source, lyrics, mp3_key, mp3_bytes, mp3_ms, mp3_tags,"
        " sound_sha256)"
        " SELECT :1, track_id, title, artist, album_id, duration_ms, source, lyrics,"
        " mp3_key, mp3_bytes, mp3_ms, mp3_tags, sound_sha256 FROM track"
        " WHERE track_id = :2",
        [cs, t],
    )
    old = lib.scalar("SELECT album_id FROM track")
    lib.cur.execute("UPDATE track SET album_id = :1", [lib.album("새 앨범")])
    # 곡은 새 앨범으로 갔지만, 되돌리기 기록이 옛 앨범을 가리켜 지우지 못한다
    assert "ORA-02292" in why(
        lambda: lib.cur.execute("DELETE FROM album WHERE album_id = :1", [old])
    )
    lib.cur.execute("DELETE FROM change_set")
    assert lib.scalar("SELECT COUNT(*) FROM track_change") == 0
