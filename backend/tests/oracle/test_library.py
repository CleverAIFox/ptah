"""보관함(library.py)을 오라클 컨테이너에서 본다. 곡은 지어낸 것이다."""

from __future__ import annotations

import hashlib

import oracledb
import pytest

from ptah.library import Alias, Change, EditRow, Library, Mp3, NewSong, Refused

from .conftest import OWNER

JPEG = b"\xff\xd8\xff\xe0" + b"jpeg" * 8
PNG = b"\x89PNG\r\n\x1a\n" + b"png!" * 8


def h(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def mp3(name: str, size: int = 1000, ms: int = 180000) -> Mp3:
    return Mp3(h("mp3" + name), size, ms, h("tags" + name), h("sound" + name))


def song(title: str = "곡", artist: str = "가수", **over: object) -> NewSong:
    values: dict[str, object] = {
        "title": title,
        "artist": artist,
        "album": "앨범",
        "art": JPEG,
        "art_mime": "image/jpeg",
        "duration_ms": 180000,
        "source": "애플",
        "lyrics_raw": "가사",
        "lyrics": "가사",
        "lyrics_made": "규칙1",
        "mp3": mp3(artist + title),
        **over,
    }
    return NewSong(**values)  # type: ignore[arg-type]


@pytest.fixture
def lib(ora: oracledb.Connection, app_pool: oracledb.ConnectionPool) -> Library:
    return Library(app_pool.acquire, schema=OWNER)


def add(lib: Library, *songs: NewSong) -> list[int]:
    return lib.add(songs)


def test_add_and_list_without_lobs(lib: Library) -> None:
    ids = add(
        lib, song("가"), song("나", edits=[EditRow(1, "웬지", "왠지", True, "맞음")])
    )
    assert len(ids) == 2 and ids[0] < ids[1]  # 자동 번호. 값은 정하지 않는다
    rows = lib.songs()
    assert [r["title"] for r in rows] == ["가", "나"]
    assert not {"lyrics", "lyrics_raw", "art"} & set(rows[0])
    assert lib.status()["songs"] == 2
    assert lib.status()["albums"] == 1  # 같은 이름, 같은 그림
    one = lib.song(ids[1])
    assert one is not None and one["lyrics"] == "가사"
    assert lib.edits_of(ids[1])[0]["after"] == "왠지"
    assert lib.art(rows[0]["album_id"]) == (JPEG, "image/jpeg")


def test_one_batch_is_all_or_nothing(lib: Library) -> None:
    add(lib, song("말랑", "Tokki"))
    with pytest.raises(Refused, match="같은 가수와 곡명"):
        add(lib, song("새 곡"), song("말랑", "tokki"))
    assert [r["title"] for r in lib.songs()] == ["말랑"]
    assert lib.exists([("TOKKI", "말랑"), ("Tokki", "없음")]) == {("TOKKI", "말랑")}


def test_python_lower_is_the_key(lib: Library) -> None:
    add(lib, song("İstanbul"))  # 파이썬과 오라클의 소문자가 다른 글자
    with pytest.raises(Refused, match="같은 가수와 곡명"):
        add(lib, song("i̇stanbul"))


def test_bad_values_give_reasons(lib: Library) -> None:
    with pytest.raises(Refused, match="쓸 수 없는 글자"):
        add(lib, song("뒤 "))
    with pytest.raises(Refused, match="1초 이상"):
        add(lib, song(mp3=mp3("x", ms=200000)))
    with pytest.raises(Refused, match="JPEG나 PNG"):
        add(lib, song(art=b"GIF89a....", art_mime="image/jpeg"))
    with pytest.raises(Refused, match="가사 모양"):
        add(lib, song(lyrics="가  나"))
    assert lib.songs() == []


def test_long_art_and_lyrics(lib: Library) -> None:
    art = JPEG + bytes(3_000_000)
    lyrics = "\n".join(["긴 노래 한 줄"] * 8000)
    add(lib, song(art=art, lyrics_raw=lyrics, lyrics=lyrics))
    row = lib.songs()[0]
    assert lib.art(row["album_id"]) == (art, "image/jpeg")
    found = lib.song(row["track_id"])
    assert found is not None and found["lyrics"] == lyrics


def test_edit_many_keeps_blanks_and_undo_restores(lib: Library) -> None:
    a, b = add(lib, song("가", "갑"), song("나", "을"))
    lib.verify([a, b])
    stamped = [r["verified_at"] for r in lib.dump()["track"]]
    new = {a: mp3("새가"), b: mp3("새나")}
    change = lib.edit([a, b], Change(artist="병"), new)
    rows = {r["track_id"]: r for r in lib.songs()}
    assert [rows[a]["artist"], rows[b]["artist"]] == ["병", "병"]
    assert [rows[a]["title"], rows[b]["title"]] == ["가", "나"]  # 빈 칸은 그대로
    assert rows[a]["verified"] == 0  # 표기가 바뀌면 도장이 빠진다
    assert lib.usage()["files"] == 4  # 되돌리기용 옛 mp3도 센다
    last = lib.last_change()
    assert last is not None and last["change_set_id"] == change and last["songs"] == 2
    undone = lib.undo(change)
    rows = {r["track_id"]: r for r in lib.songs()}
    assert [rows[a]["artist"], rows[b]["artist"]] == ["갑", "을"]
    assert rows[a]["mp3_key"] == mp3("갑가").key  # 옛 mp3로 돌아간다
    assert rows[a]["verified"] == 1  # 옛 도장도 돌아온다
    assert [r["verified_at"] for r in lib.dump()["track"]] == stamped  # 1초 아래까지
    assert sorted(undone.orphans) == sorted(m.key for m in new.values())
    assert lib.usage()["files"] == 2
    after = lib.dump()
    again = lib.undo(change)  # 두 번 보내도 한 번만 된다(ADR-0014)
    assert again.already and again.tracks == [] and again.orphans == []
    assert lib.dump() == after


def test_undo_refuses_when_a_later_change_touches_the_same_song(lib: Library) -> None:
    a, b = add(lib, song("가", "갑"), song("나", "을"))
    first = lib.edit([a, b], Change(artist="병"), {a: mp3("1가"), b: mp3("1나")})
    later = lib.edit([a], Change(artist="정"), {a: mp3("2가")})
    with pytest.raises(Refused, match="나중 것부터"):
        lib.undo(first)
    lib.undo(later)
    lib.undo(first)  # 나중 것을 되돌리면 된다
    rows = {r["track_id"]: r for r in lib.songs()}
    assert [rows[a]["artist"], rows[b]["artist"]] == ["갑", "을"]


def test_change_set_number_given_before_commit(lib: Library) -> None:
    (a,) = add(lib, song("가"))
    row = lib.song(a)
    assert row is not None
    key = str(row["mp3_key"])
    assert lib.tracks_by_mp3([key]) == {key: a}
    cs = lib.new_change_set_id()
    assert lib.change_set(cs) is None  # 받기만 하고 쓰지 않았다
    assert lib.delete([a], cs) == cs
    found = lib.change_set(cs)
    assert found is not None and found["kind"] == "삭제" and found["undone_at"] is None
    assert lib.tracks_by_mp3([key]) == {}  # 지운 곡은 없다
    lib.undo(cs)
    assert lib.tracks_by_mp3([key, "없는것"]) == {key: a}


def test_new_art_makes_a_new_album_and_keeps_the_old(lib: Library) -> None:
    a, b = add(lib, song("가"), song("나"))
    old = lib.songs()[0]["album_id"]
    lib.edit([a], Change(art=PNG, art_mime="image/png"), {a: mp3("새")})
    rows = {r["track_id"]: r for r in lib.songs()}
    assert rows[a]["album_id"] != old and rows[b]["album_id"] == old
    assert lib.art(old) == (JPEG, "image/jpeg")
    lib.edit([b], Change(art=PNG, art_mime="image/png"), {b: mp3("새2")})
    rows = {r["track_id"]: r for r in lib.songs()}
    assert rows[a]["album_id"] == rows[b]["album_id"]  # 같은 이름, 같은 그림은 찾는다


def test_edit_refuses_all_when_one_is_bad(lib: Library) -> None:
    a, b = add(lib, song("가"), song("나"))
    with pytest.raises(Refused, match="같은 가수와 곡명"):
        lib.edit([a, b], Change(title="같음"), {a: mp3("1"), b: mp3("2")})
    assert [r["title"] for r in lib.songs()] == ["가", "나"]
    assert lib.last_change() is None
    with pytest.raises(Refused, match="맞지 않아요"):
        lib.edit([a, b], Change(title="다른"), {a: mp3("1")})


def test_undo_brings_back_the_old_lyrics_edits(lib: Library) -> None:
    """가사를 고친 수정을 되돌리면 교정 기록도 옛것으로 돌아간다(ADR-0014)."""
    old = [EditRow(1, "웬지", "왠지", True, "맞음")]
    a, b = add(lib, song("가", edits=old), song("나"))  # 나는 교정 기록이 없다
    new = [EditRow(1, "됬다", "됐다", True, None)]
    change = lib.edit(
        [a, b],
        Change(lyrics="새 가사", lyrics_raw="새 가사"),
        {a: mp3("새가"), b: mp3("새나")},
        {a: new, b: new},
    )
    assert [e["before"] for e in lib.edits_of(a)] == ["됬다"]
    assert [e["before"] for e in lib.edits_of(b)] == ["됬다"]
    lib.undo(change)
    assert [e["before"] for e in lib.edits_of(a)] == ["웬지"]
    assert lib.edits_of(b) == []
    # 가사를 바꾸지 않은 수정은 교정 기록을 건드리지 않는다
    other = lib.edit([a], Change(artist="딴 가수"), {a: mp3("딴")})
    lib.undo(other)
    assert [e["before"] for e in lib.edits_of(a)] == ["웬지"]


def test_delete_hides_and_undo_returns(lib: Library) -> None:
    a, b = add(lib, song("가"), song("나"))
    p = lib.new_playlist("밤")
    lib.set_playlist(p, [b, a])
    change = lib.delete([a])
    assert [r["title"] for r in lib.songs()] == ["나"]
    assert lib.playlists()[0]["tracks"] == [b]  # 플레이리스트 줄은 남고 숨는다
    lib.set_playlist(p, [b])
    lib.undo(change)
    assert lib.playlists()[0]["tracks"] == [b, a]


def test_undo_blocked_by_same_name(lib: Library) -> None:
    (a,) = add(lib, song("말랑", "Tokki"))
    change = lib.delete([a])
    add(lib, song("말랑", "TOKKI"))
    with pytest.raises(
        Refused, match="같은 이름의 곡이 이미 있어 되돌리지 못해요: Tokki - 말랑"
    ):
        lib.undo(change)


def test_purge_after_seven_days(
    lib: Library, oracle_owner: oracledb.Connection
) -> None:
    a, b = add(lib, song("가"), song("나", album="다른 앨범"))
    lib.edit([a], Change(title="가2"), {a: mp3("가2")})
    lib.delete([b])
    assert lib.purge().tracks == 0  # 아직 7일이 안 됐다
    cur = oracle_owner.cursor()
    cur.execute(f"UPDATE {OWNER}.change_set SET changed_at = changed_at - 8")
    cur.execute(f"UPDATE {OWNER}.track SET deleted_at = deleted_at - 8")
    oracle_owner.commit()
    done = lib.purge()
    assert (done.tracks, done.change_sets, done.albums) == (1, 2, 1)
    assert sorted(done.orphans) == sorted([mp3("가수가").key, mp3("가수나").key])
    assert lib.usage()["files"] == 1


def test_forget_now(lib: Library) -> None:
    a, b = add(lib, song("가"), song("나", album="다른"))
    lib.delete([a, b])
    gone = lib.forget([a, b])
    assert len(gone) == 2 and lib.status()["albums"] == 0
    assert lib.dump()["album"] == []


def test_playlists(lib: Library) -> None:
    a, b, c = add(lib, song("가"), song("나"), song("다"))
    p = lib.new_playlist("밤")
    lib.set_playlist(p, [c, a, b])
    lib.set_playlist(p, [a, b])  # 제외
    assert lib.playlists()[0]["tracks"] == [a, b]
    with pytest.raises(Refused, match="같은 이름의 플레이리스트"):
        lib.new_playlist("밤")
    lib.rename_playlist(p, "새벽")
    with pytest.raises(Refused, match="두 번"):
        lib.set_playlist(p, [a, a])
    lib.drop_playlist(p)
    assert lib.playlists() == []


def test_verify_all_or_nothing(lib: Library) -> None:
    (a,) = add(lib, song())
    assert lib.verify([a, 99]) == [99]
    assert lib.songs()[0]["verified"] == 0
    assert lib.verify([a]) == []
    assert lib.status()["unverified"] == 0


def test_keep_words(lib: Library) -> None:
    lib.keep("사랑 해")
    lib.keep("사랑해")
    assert lib.keep_words() == ["사랑해"]


def test_dump_reads_one_moment(lib: Library) -> None:
    add(lib, song())
    tables = lib.dump()
    assert set(tables) == {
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
    }
    assert "art" not in tables["album"][0]
    assert lib.art_by_sha(tables["album"][0]["art_sha256"]) == JPEG


def test_db_bytes_counts_the_owner_tables(lib: Library) -> None:
    """앱 사용자로 붙어도 주인 스키마의 표 크기를 잰다(18GB 경고에 쓴다)."""
    add(lib, song("크기"))
    assert lib.db_bytes() > 0


# ── 가수 별칭(ADR-0015)
def _alias(alias: str, artist: str) -> Alias:
    from ptah.artists import alias_key

    return Alias(alias_key(alias), alias, artist)


def test_alias_is_saved_with_the_songs(lib: Library) -> None:
    add(lib, song("가", "가나"))
    lib.add([song("나", "가나")], [_alias("GANA(가나)", "가나")])
    assert {k: (a.alias, a.artist) for k, a in lib.aliases().items()} == {
        "gana(가나)": ("GANA(가나)", "가나")
    }
    lib.add([song("다", "다른 이")], [_alias("GANA(가나)", "GANA(가나)")])
    assert lib.aliases()["gana(가나)"].artist == "GANA(가나)"  # 다시 답하면 바꾼다


def test_failed_save_keeps_no_answer(lib: Library) -> None:
    add(lib, song("가", "가나"))
    with pytest.raises(Exception):  # noqa: B017, PT011 - 같은 곡: 저장이 통째로 취소된다
        lib.add([song("가", "가나")], [_alias("GANA", "가나")])
    assert lib.aliases() == {}


def test_alias_follows_a_full_rename_and_undo_restores(lib: Library) -> None:
    a, b = add(lib, song("가", "가나"), song("나", "가나, 을"))
    lib.add([song("다", "병")], [_alias("GANA", "가나")])
    one = lib.edit([a], Change(artist="가나다"), {a: mp3("1가")})
    assert lib.aliases()["gana"].artist == "가나"  # 다른 곡에 옛 표기가 남았다
    lib.undo(one)
    full = lib.edit([a, b], Change(artist="가나다"), {a: mp3("2가"), b: mp3("2나")})
    # 첫 곡의 자리가 `가나 → 가나다`를 알리고, 옛 표기가 하나도 남지 않았다
    assert lib.aliases()["gana"].artist == "가나다"
    lib.undo(full)
    assert lib.aliases()["gana"].artist == "가나"
    c = lib.edit([b], Change(artist="가나다, 을"), {b: mp3("3나")})
    assert lib.aliases()["gana"].artist == "가나"  # 첫 곡에 남았다
    d = lib.edit([a], Change(artist="가나다"), {a: mp3("3가")})
    assert lib.aliases()["gana"].artist == "가나다"  # 이제 옛 표기가 하나도 없다
    assert lib.dump()["artist_alias_change"]
    lib.undo(d)
    assert lib.aliases()["gana"].artist == "가나"
    assert lib.dump()["artist_alias_change"] == []
    lib.undo(c)
    assert lib.aliases()["gana"].artist == "가나"
