"""DB 저장과 다듬기 시험."""

from dataclasses import replace

import psycopg
import pytest
from fakes import PNG, spelling

from ptah import register
from ptah.inbox import read_inbox

pytestmark = pytest.mark.usefixtures("stamped")


def test_save_twice_changes_nothing(box, conn):
    song = read_inbox(box()).songs[0]
    assert [register.save(conn, song), register.save(conn, song)] == [
        "새로 넣음",
        "그대로",
    ]


def test_save_applies_rules_and_keeps_raw(box, conn):
    register.save(conn, read_inbox(box(words="가  나 \n\n\n\n다’s")).songs[0])
    row = conn.execute("SELECT lyrics, lyrics_raw FROM track").fetchone()
    assert row == ("가 나\n\n다's", "가  나 \n\n\n\n다’s")


def test_edited_file_updates_song(box, conn):
    root = box()
    register.save(conn, read_inbox(root).songs[0])
    (root / "가사" / "가끔.txt").write_text("고친 가사", encoding="utf-8")
    assert register.save(conn, read_inbox(root).songs[0]) == "고침"
    assert conn.execute("SELECT lyrics FROM track").fetchall() == [("고친 가사",)]


def test_new_art_leaves_no_orphan_album(box, conn):
    root = box()
    register.save(conn, read_inbox(root).songs[0])
    (root / "앨범아트" / "가끔 - Single.jfif").write_bytes(PNG)
    register.save(conn, read_inbox(root).songs[0])
    assert conn.execute("SELECT art_mime FROM album").fetchall() == [("image/png",)]


def test_same_album_is_stored_once(box, conn):
    box("노래1/가//OST///3:00", "가-노래1", 180, "노래1", "OST")
    root = box("노래2/나//OST///3:00", "나-노래2", 180, "노래2", None)
    for s in read_inbox(root).songs:
        register.save(conn, s)
    assert conn.execute("SELECT count(*) FROM album").fetchone() == (1,)


def test_not_an_image_is_refused(box, conn):
    with pytest.raises(psycopg.errors.IntegrityError):
        register.save(conn, read_inbox(box(image=b"<html>")).songs[0])
    assert conn.execute("SELECT count(*) FROM album").fetchone() == (0,)


def test_empty_lyrics_means_instrumental(box, conn):
    register.save(conn, read_inbox(box(words="")).songs[0])
    assert conn.execute("SELECT lyrics FROM track").fetchone() == ("",)


def test_saving_again_keeps_polished_lyrics(box, conn):
    song = read_inbox(box(words="않좋아 정말이야")).songs[0]
    register.save(conn, song)
    list(register.polish_all(conn, spelling(("않좋아", "안 좋아")), "m"))
    assert register.save(conn, song) == "그대로"
    assert conn.execute("SELECT lyrics FROM track").fetchone() == ("안 좋아 정말이야",)


def test_fixing_other_columns_keeps_polished_lyrics(box, conn):
    song = read_inbox(box(words="않좋아 정말이야")).songs[0]
    register.save(conn, song)
    list(register.polish_all(conn, spelling(("않좋아", "안 좋아")), "m"))
    moved = replace(song, entry=replace(song.entry, album="다른 앨범"))
    assert register.save(conn, moved) == "고침"
    row = conn.execute("SELECT lyrics, lyrics_made IS NULL FROM track").fetchone()
    assert row == ("안 좋아 정말이야", False)


def test_keeping_word_that_was_never_changed_redoes_nothing(box, conn):
    register.save(conn, read_inbox(box(words="푸른 바다 정말이야")).songs[0])
    list(register.polish_all(conn, spelling(("바다", "하늘")), "m"))
    assert register.keep_word(conn, "바다") == 0


def test_polish_resumes_and_repeats_only_when_basis_changes(box, conn):
    register.save(conn, read_inbox(box(words="않좋아 정말이야")).songs[0])
    ask = spelling(("않좋아", "안 좋아"))
    assert [d.name for d in register.polish_all(conn, ask, "m")] == ["Crush - 가끔"]
    assert list(register.polish_all(conn, ask, "m")) == []
    assert len(list(register.polish_all(conn, ask, "다른 모델"))) == 1
    row = conn.execute("SELECT line_no, before, after, applied FROM lyrics_edit")
    assert row.fetchall() == [(1, "않좋아", "안 좋아", True)]


def test_kept_word_is_undone_everywhere(box, conn):
    register.save(conn, read_inbox(box(words="오늘은 웬지 좋아")).songs[0])
    ask = spelling(("웬지", "왠지"))
    list(register.polish_all(conn, ask, "m"))
    assert conn.execute("SELECT lyrics FROM track").fetchone() == ("오늘은 왠지 좋아",)
    assert register.keep_word(conn, "웬지") == 1
    list(register.polish_all(conn, ask, "m"))
    assert conn.execute("SELECT lyrics FROM track").fetchone() == ("오늘은 웬지 좋아",)


def test_failed_song_is_left_for_next_time(box, conn):
    register.save(
        conn,
        read_inbox(box(words="우산도 없이 걷던 골목길\n자꾸만 생각나는 밤")).songs[0],
    )
    done = list(register.polish_all(conn, lambda p, t: "한 줄로 합쳐 버림", "m"))
    assert done[0].result is None
    assert conn.execute("SELECT lyrics_made FROM track").fetchone() == (None,)


def test_kept_spacing_redoes_only_songs_with_that_word(conn, box):
    box(words="술 한잔에 널 잊어")
    root = box(
        "노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2", words="비가 내려"
    )
    for song in read_inbox(root).songs:
        register.save(conn, song)
    list(register.polish_all(conn, spelling(), "m"))
    assert register.keep_word(conn, "한잔") == 1
    list(register.polish_all(conn, spelling(), "m"))
    rows = conn.execute("SELECT lyrics FROM track ORDER BY track_id").fetchall()
    assert rows == [("술 한잔에 널 잊어",), ("비가 내려",)]
    assert register.keep_word(conn, "한 잔") == 1  # 마음을 바꾸면 새것만 남는다
    kept = conn.execute("SELECT word FROM lyrics_keep").fetchall()
    assert kept == [("한 잔",)]


def test_changes_are_grouped_across_songs(conn, box):
    box(words="너를 만난게\n오늘은 웬지 좋아")
    root = box(
        "노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2", words="널 만난게"
    )
    for song in read_inbox(root).songs:
        register.save(conn, song)
    assert register.changes(conn) == []  # 아직 안 다듬은 곡은 뺀다
    list(register.polish_all(conn, spelling(("웬지", "왠지")), "m"))
    found = register.changes(conn)
    assert [(c.before, c.after, c.songs) for c in found] == [
        ("만난게", "만난 게", 2),
        ("웬지", "왠지", 1),
    ]
    assert "만난 게" in found[0].where


def never(prompt, text):
    raise AssertionError("띄어쓰기 규칙만 바뀌면 모델을 부르지 않는다")


def test_new_layout_rule_redoes_every_song_without_the_model(conn, box, monkeypatch):
    """띄어쓰기와 줄은 원본과 이미 고친 글자로 다시 만든다(사용자 지시)."""
    register.save(
        conn,
        read_inbox(
            box(words="오늘은 웬지 좋아 너와 함께\n널 볼때마다 생각이 나")
        ).songs[0],
    )
    list(register.polish_all(conn, spelling(("웬지", "왠지")), "m"))
    assert register.relayout_all(conn, "m") == 0  # 규칙이 같으면 할 일이 없다
    monkeypatch.setattr(register, "LAYOUT_VERSION", 99)
    assert register.polish_left(conn, "m") == 1
    assert register.relayout_all(conn, "m") == 1
    assert register.polish_left(conn, "m") == 0
    assert list(register.polish_all(conn, never, "m")) == []
    assert conn.execute("SELECT lyrics FROM track").fetchone() == (
        "오늘은 왠지 좋아 너와 함께\n널 볼 때마다 생각이 나",
    )
    rows = conn.execute("SELECT line_no, before, after, applied FROM lyrics_edit")
    assert rows.fetchall() == [(1, "웬지", "왠지", True)]


def test_record_from_before_the_check_version_is_rebuilt(conn, box):
    """검사 판이 없던 옛 기록도 모델 없이 다시 만든다. 모델에게 다시 물으면 안 된다."""
    register.save(conn, read_inbox(box(words="오늘은 웬지 좋아")).songs[0])
    list(register.polish_all(conn, spelling(("웬지", "왠지")), "m"))
    old = register._made("m").replace(f" 검사{register.CHECK_VERSION}", "")
    old = old.replace(f"줄{register.LAYOUT_VERSION}", "줄1")
    conn.execute("UPDATE track SET lyrics_made = %s", (old,))
    assert register.polish_left(conn, "m") == 1
    assert register.relayout_all(conn, "m") == 1
    assert register.polish_left(conn, "m") == 0


def test_new_spelling_rule_still_asks_the_model(conn, box, monkeypatch):
    register.save(conn, read_inbox(box(words="오늘은 웬지 좋아")).songs[0])
    list(register.polish_all(conn, spelling(("웬지", "왠지")), "m"))
    monkeypatch.setattr(register, "POLISH_VERSION", 99)
    assert register.relayout_all(conn, "m") == 0
    assert register.polish_left(conn, "m") == 1


def test_undone_edit_is_not_applied_again(conn, box, monkeypatch):
    register.save(conn, read_inbox(box(words="오늘은 웬지 좋아")).songs[0])
    list(register.polish_all(conn, spelling(("웬지", "왠지")), "m"))
    conn.execute("UPDATE lyrics_edit SET applied = false, verdict = '틀림'")
    monkeypatch.setattr(register, "LAYOUT_VERSION", 99)
    assert register.relayout_all(conn, "m") == 1
    assert conn.execute("SELECT lyrics FROM track").fetchone() == ("오늘은 웬지 좋아",)


def test_new_check_applies_blocked_fix_without_the_model(conn, box, monkeypatch):
    """막는 기준만 바뀌면 전에 낸 고침을 다시 보고, 분명한 것은 판정 없이 쓴다."""
    from ptah import finish, sound

    known = sound._KNOWN
    monkeypatch.setattr(sound, "_KNOWN", ())
    register.save(conn, read_inbox(box(words="그건 다 내 거에요")).songs[0])
    list(register.polish_all(conn, spelling(("거에요", "거예요")), "m"))
    assert conn.execute("SELECT applied FROM lyrics_edit").fetchall() == [(False,)]
    monkeypatch.setattr(sound, "_KNOWN", known)
    monkeypatch.setattr(register, "CHECK_VERSION", 99)
    assert register.relayout_all(conn, "m") == 1
    assert conn.execute("SELECT lyrics FROM track").fetchone() == ("그건 다 내 거예요",)
    rows = conn.execute("SELECT applied, verdict FROM lyrics_edit").fetchall()
    assert rows == [(True, "규칙")]
    assert len(conn.execute(finish._READY).fetchall()) == 1  # 판정 없이 mp3로 간다


def test_newly_allowed_fix_waits_for_the_judge(conn, box, monkeypatch):
    from ptah import finish

    register.save(conn, read_inbox(box(words="오늘은 웬지 좋아")).songs[0])
    register.keep_word(conn, "웬지")
    list(register.polish_all(conn, spelling(("웬지", "왠지")), "m"))
    assert conn.execute("SELECT applied FROM lyrics_edit").fetchall() == [(False,)]
    conn.execute("DELETE FROM lyrics_keep")
    monkeypatch.setattr(register, "CHECK_VERSION", 99)
    assert register.relayout_all(conn, "m") == 1
    rows = conn.execute("SELECT applied, verdict FROM lyrics_edit").fetchall()
    assert rows == [(True, None)]
    assert conn.execute(finish._READY).fetchall() == []  # 판정자가 보기 전에는 멈춘다


def test_known_fix_is_not_asked_to_the_judge(conn, box):
    register.save(conn, read_inbox(box(words="그건 다 내 거에요")).songs[0])
    list(register.polish_all(conn, spelling(("거에요", "거예요")), "m"))
    rows = conn.execute("SELECT applied, verdict FROM lyrics_edit").fetchall()
    assert rows == [(True, "규칙")]


def test_lyrics_command_skips_the_model_for_layout_only(conn, box, monkeypatch, pg):
    from ptah import cli

    register.save(conn, read_inbox(box(words="오늘은 웬지 좋아 너와 함께")).songs[0])
    list(
        register.polish_all(
            conn, spelling(("웬지", "왠지")), f"{cli.MODEL} {cli.JUDGE}"
        )
    )
    conn.execute("UPDATE lyrics_edit SET verdict = '맞음'")
    monkeypatch.setattr(register, "LAYOUT_VERSION", 99)

    def off():
        raise AssertionError("모델을 켜면 안 된다")

    monkeypatch.setattr(cli, "serving", off)
    monkeypatch.setattr(cli, "ask_gemma", off)
    monkeypatch.setattr(cli.db, "connect", lambda dbname="ptah_test": conn)
    monkeypatch.setattr(cli.db, "backup", lambda home: pg / "b.dump")
    monkeypatch.setenv("PTAH_HOME", str(pg))
    said = []
    assert cli._lyrics(say=said.append) == 0
    assert said[0] == "다시 만든 곡 1 (모델 없이)"


def test_lyrics_command_counts_songs_and_verdicts(conn, box, monkeypatch, pg):
    """다듬기와 판정은 몇 번째인지 보인다(12/98)."""
    from contextlib import nullcontext

    from ptah import cli

    for name in ("가끔", "나중"):
        line = f"{name}/Crush//{name} - Single///4:23"
        register.save(
            conn,
            read_inbox(
                box(
                    line=line,
                    mp3_name=f"Crush-{name}",
                    text=name,
                    art=f"{name} - Single",
                    words="오늘은 웬지 좋아",
                )
            ).songs[-1],
        )
    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", lambda: spelling(("웬지", "왠지")))
    monkeypatch.setattr(cli.db, "connect", lambda dbname="ptah_test": conn)
    monkeypatch.setattr(cli.db, "backup", lambda home: pg / "b.dump")
    monkeypatch.setenv("PTAH_HOME", str(pg))
    said = []
    assert cli._lyrics(say=said.append) == 0
    assert [s.split()[:2] for s in said[:2]] == [["✓", "1/2"], ["✓", "2/2"]]
    assert said[2].startswith("1/2 맞음") and said[3].startswith("2/2 맞음")
