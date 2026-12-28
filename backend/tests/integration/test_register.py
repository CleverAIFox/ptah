"""곡 넣기(R2와 D1)와 다듬기 시험."""

import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fakes import PNG, files, mp3, picked, songs, spelling

from ptah import cli, cloud, ingest, register
from ptah.cloud import step
from ptah.ingest import Problem

pytestmark = pytest.mark.usefixtures("stamped")


def one(store):
    return store.one("song", track_id=1)


def lyrics(store):
    return [r["lyrics"] for r in store.rows("all_lyrics")]


def edits(store, track_id=1):
    return [
        (r["line_no"], r["before"], r["after"], r["applied"], r["verdict"])
        for r in store.rows("edits_of", track_id=track_id)
    ]


def test_save_twice_changes_nothing(box, store):
    [song] = songs(box())
    assert [register.save(store, song), register.save(store, song)] == [
        "새로 넣음",
        "그대로",
    ]
    assert store.one("status")["songs"] == 1


def test_save_applies_rules_and_keeps_raw(box, store):
    register.save(store, songs(box(words="가  나 \n\n\n\n다’s"))[0])
    row = one(store)
    assert (row["lyrics"], row["lyrics_raw"]) == (
        "가 나\n\n다's",
        "가  나 \n\n\n\n다’s",
    )


def test_files_go_to_r2_named_by_their_content(box, store):
    root = box()
    register.save(store, songs(root)[0])
    row = one(store)
    assert row["mp3_key"] == cloud.sha256_file(root / "Tokki-말랑.mp3")
    assert row["art_key"] == cloud.sha256_file(root / "말랑 - Single.jfif")
    assert store.get(row["mp3_key"]) == (root / "Tokki-말랑.mp3").read_bytes()
    assert abs(row["mp3_ms"] - 263000) < 1000 and row["mp3_done"] == 0


def test_edited_file_updates_song(box, store):
    root = box()
    register.save(store, songs(root)[0])
    (root / "말랑.txt").write_text("고친 가사", encoding="utf-8")
    assert register.save(store, songs(root)[0]) == "고침"
    assert lyrics(store) == ["고친 가사"]


def test_new_art_leaves_no_orphan_album(box, store):
    root = box()
    register.save(store, songs(root)[0])
    (root / "말랑 - Single.jfif").write_bytes(PNG)
    assert register.save(store, songs(root)[0]) == "고침"
    assert store.one("album_art", album_id=1) is None  # 옛 앨범은 지워졌다
    assert store.one("album_art", album_id=one(store)["album_id"])["mime"] == (
        "image/png"
    )


def test_same_album_is_stored_once(box, store):
    box("노래1/가//OST///3:00", "가-노래1", 180, "노래1", "OST")
    root = box("노래2/나//OST///3:00", "나-노래2", 180, "노래2", None)
    for s in songs(root):
        register.save(store, s)
    assert store.one("status")["albums"] == 1


def test_not_an_image_is_refused(box, store, tmp_path):
    root = box(image=b"<html>")
    plan = picked(root).plan()
    assert plan.refused == [("말랑 - Single.jfif", "JPEG나 PNG 그림이 아니에요")]
    assert "앨범아트가 없어요" in " ".join(plan.bad()[0].problems)
    with pytest.raises(cloud.Refused):  # 이름만 바꾼 것도 Worker가 내용으로 거부한다
        register.upload(store, root / "말랑 - Single.jfif", root / "Tokki-말랑.mp3")
    assert store.usage()["files"] == 0 and store.one("status")["songs"] == 0


def test_song_with_problems_is_never_saved(box, store):
    [bad] = picked(box(text=None)).plan().songs
    with pytest.raises(Problem, match="짝이 다 맞지 않은"):
        register.save(store, bad)
    assert store.usage()["files"] == 0


def test_empty_lyrics_means_instrumental(box, store):
    register.save(store, songs(box(words=""))[0])
    assert lyrics(store) == [""]


def test_saving_again_keeps_polished_lyrics(box, store):
    [song] = songs(box(words="않좋아 정말이야"))
    register.save(store, song)
    list(register.polish_all(store, spelling(("않좋아", "안 좋아")), "m"))
    assert register.save(store, song) == "그대로"
    assert lyrics(store) == ["안 좋아 정말이야"]


def test_fixing_other_columns_keeps_polished_lyrics(box, store):
    [song] = songs(box(words="않좋아 정말이야"))
    register.save(store, song)
    list(register.polish_all(store, spelling(("않좋아", "안 좋아")), "m"))
    assert song.entry is not None
    moved = replace(song, entry=replace(song.entry, album="다른 앨범"))
    assert register.save(store, moved) == "고침"
    row = one(store)
    assert (row["lyrics"], row["album"]) == ("안 좋아 정말이야", "다른 앨범")
    assert register.polish_left(store, "m") == 0  # 다듬은 기록이 남아 있다


def test_keeping_word_that_was_never_changed_redoes_nothing(box, store):
    register.save(store, songs(box(words="푸른 바다 정말이야"))[0])
    list(register.polish_all(store, spelling(("바다", "하늘")), "m"))
    assert register.keep_word(store, "바다") == 0


def test_polish_resumes_and_repeats_only_when_basis_changes(box, store):
    register.save(store, songs(box(words="않좋아 정말이야"))[0])
    ask = spelling(("않좋아", "안 좋아"))
    assert [d.name for d in register.polish_all(store, ask, "m")] == ["Tokki - 말랑"]
    assert list(register.polish_all(store, ask, "m")) == []
    assert len(list(register.polish_all(store, ask, "다른 모델"))) == 1
    assert edits(store) == [(1, "않좋아", "안 좋아", 1, "규칙")]


def test_kept_word_is_undone_everywhere(box, store):
    register.save(store, songs(box(words="오늘은 웬지 좋아"))[0])
    ask = spelling(("웬지", "왠지"))
    list(register.polish_all(store, ask, "m"))
    assert lyrics(store) == ["오늘은 왠지 좋아"]
    assert register.keep_word(store, "웬지") == 1
    list(register.polish_all(store, ask, "m"))
    assert lyrics(store) == ["오늘은 웬지 좋아"]


def test_failed_song_is_left_for_next_time(box, store):
    register.save(
        store, songs(box(words="우산도 없이 걷던 골목길\n자꾸만 생각나는 밤"))[0]
    )
    done = list(register.polish_all(store, lambda p, t: "한 줄로 합쳐 버림", "m"))
    assert done[0].result is None
    assert store.one("status")["unpolished"] == 1


def test_kept_spacing_redoes_only_songs_with_that_word(store, box):
    box(words="술 한잔에 널 잊어")
    root = box(
        "노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2", words="비가 내려"
    )
    for song in songs(root):
        register.save(store, song)
    list(register.polish_all(store, spelling(), "m"))
    assert register.keep_word(store, "한잔") == 1
    list(register.polish_all(store, spelling(), "m"))
    assert lyrics(store) == ["술 한잔에 널 잊어", "비가 내려"]
    assert register.keep_word(store, "한 잔") == 1  # 마음을 바꾸면 새것만 남는다
    assert store.rows("keep_words") == [{"word": "한 잔"}]


def test_changes_are_grouped_across_songs(store, box):
    box(words="너를 만난게\n오늘은 웬지 좋아")
    root = box(
        "노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2", words="널 만난게"
    )
    for song in songs(root):
        register.save(store, song)
    assert register.changes(store) == []  # 아직 안 다듬은 곡은 뺀다
    list(register.polish_all(store, spelling(("웬지", "왠지")), "m"))
    found = register.changes(store)
    assert [(c.before, c.after, c.songs) for c in found] == [
        ("만난게", "만난 게", 2),
        ("웬지", "왠지", 1),
    ]
    assert "만난 게" in found[0].where


def never(prompt, text):
    raise AssertionError("띄어쓰기 규칙만 바뀌면 모델을 부르지 않는다")


def test_new_layout_rule_redoes_every_song_without_the_model(store, box, monkeypatch):
    """띄어쓰기와 줄은 원본과 이미 고친 글자로 다시 만든다(사용자 지시)."""
    register.save(
        store,
        songs(box(words="오늘은 웬지 좋아 너와 함께\n널 볼때마다 생각이 나"))[0],
    )
    list(register.polish_all(store, spelling(("웬지", "왠지")), "m"))
    assert register.relayout_all(store, "m") == 0  # 규칙이 같으면 할 일이 없다
    monkeypatch.setattr(register, "LAYOUT_VERSION", 99)
    assert register.polish_left(store, "m") == 1
    assert register.relayout_all(store, "m") == 1
    assert register.polish_left(store, "m") == 0
    assert list(register.polish_all(store, never, "m")) == []
    assert lyrics(store) == ["오늘은 왠지 좋아 너와 함께\n널 볼 때마다 생각이 나"]
    assert edits(store) == [(1, "웬지", "왠지", 1, None)]


def test_record_from_before_the_check_version_is_rebuilt(store, box):
    """검사 판이 없던 옛 기록도 모델 없이 다시 만든다. 모델에게 다시 물으면 안 된다."""
    register.save(store, songs(box(words="오늘은 웬지 좋아"))[0])
    list(register.polish_all(store, spelling(("웬지", "왠지")), "m"))
    old = register._made("m").replace(f" 검사{register.CHECK_VERSION}", "")
    old = old.replace(f"줄{register.LAYOUT_VERSION}", "줄1")
    row = one(store)
    store.run(
        step(
            "save_lyrics",
            track_id=1,
            lyrics=row["lyrics"],
            made=old,
            raw=row["lyrics_raw"],
        )
    )
    assert register.polish_left(store, "m") == 1
    assert register.relayout_all(store, "m") == 1
    assert register.polish_left(store, "m") == 0


def test_new_spelling_rule_still_asks_the_model(store, box, monkeypatch):
    register.save(store, songs(box(words="오늘은 웬지 좋아"))[0])
    list(register.polish_all(store, spelling(("웬지", "왠지")), "m"))
    monkeypatch.setattr(register, "POLISH_VERSION", 99)
    assert register.relayout_all(store, "m") == 0
    assert register.polish_left(store, "m") == 1


def judged(store, verdict, applied):
    """모든 고친 말에 판정을 적는다."""
    for r in store.rows("edits_of", track_id=1):
        store.run(
            step(
                "set_verdict",
                track_id=1,
                line_no=r["line_no"],
                before=r["before"],
                after=r["after"],
                verdict=verdict,
                applied=applied,
            )
        )


def test_undone_edit_is_not_applied_again(store, box, monkeypatch):
    register.save(store, songs(box(words="오늘은 웬지 좋아"))[0])
    list(register.polish_all(store, spelling(("웬지", "왠지")), "m"))
    judged(store, "틀림", 0)
    monkeypatch.setattr(register, "LAYOUT_VERSION", 99)
    assert register.relayout_all(store, "m") == 1
    assert lyrics(store) == ["오늘은 웬지 좋아"]


def test_new_check_applies_blocked_fix_without_the_model(store, box, monkeypatch):
    """막는 기준만 바뀌면 전에 낸 고침을 다시 보고, 분명한 것은 판정 없이 쓴다."""
    from ptah import finish, sound

    known = sound._KNOWN
    monkeypatch.setattr(sound, "_KNOWN", ())
    register.save(store, songs(box(words="그건 다 내 거에요"))[0])
    list(register.polish_all(store, spelling(("거에요", "거예요")), "m"))
    assert [e[3] for e in edits(store)] == [0]
    monkeypatch.setattr(sound, "_KNOWN", known)
    monkeypatch.setattr(register, "CHECK_VERSION", 99)
    assert register.relayout_all(store, "m") == 1
    assert lyrics(store) == ["그건 다 내 거예요"]
    assert [e[3:] for e in edits(store)] == [(1, "규칙")]
    assert finish.ready(store) == [1]  # 판정 없이 mp3로 간다


def test_newly_allowed_fix_waits_for_the_judge(store, box, monkeypatch):
    from ptah import finish

    register.save(store, songs(box(words="오늘은 웬지 좋아"))[0])
    register.keep_word(store, "웬지")
    list(register.polish_all(store, spelling(("웬지", "왠지")), "m"))
    assert [e[3] for e in edits(store)] == [0]
    store.run(step("drop_keep_like", word="웬지"))
    monkeypatch.setattr(register, "CHECK_VERSION", 99)
    assert register.relayout_all(store, "m") == 1
    assert [e[3:] for e in edits(store)] == [(1, None)]
    assert finish.ready(store) == []  # 판정자가 보기 전에는 멈춘다


def test_known_fix_is_not_asked_to_the_judge(store, box):
    register.save(store, songs(box(words="그건 다 내 거에요"))[0])
    list(register.polish_all(store, spelling(("거에요", "거예요")), "m"))
    assert [e[3:] for e in edits(store)] == [(1, "규칙")]


def test_lyrics_command_skips_the_model_for_layout_only(store, box, monkeypatch):
    register.save(store, songs(box(words="오늘은 웬지 좋아 너와 함께"))[0])
    list(
        register.polish_all(
            store, spelling(("웬지", "왠지")), f"{cli.MODEL} {cli.JUDGE}"
        )
    )
    judged(store, "맞음", 1)
    monkeypatch.setattr(register, "LAYOUT_VERSION", 99)

    def off():
        raise AssertionError("모델을 켜면 안 된다")

    monkeypatch.setattr(cli, "serving", off)
    monkeypatch.setattr(cli, "ask_gemma", off)
    said = []
    assert cli._lyrics(say=said.append) == 0
    assert said[0] == "다시 만든 곡 1 (모델 없이)"


def test_lyrics_command_counts_songs_and_verdicts(store, box, monkeypatch):
    """다듬기와 판정은 몇 번째인지 보인다(12/98)."""
    from contextlib import nullcontext

    for name in ("말랑", "나중"):
        line = f"{name}/Tokki//{name} - Single///4:23"
        root = box(
            line=line,
            mp3_name=f"Tokki-{name}",
            text=name,
            art=f"{name} - Single",
            words="오늘은 웬지 좋아",
        )
    for song in songs(root):
        register.save(store, song)
    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", lambda: spelling(("웬지", "왠지")))
    said = []
    seen = []
    assert cli._lyrics(say=said.append, progress=lambda *a: seen.append(a)) == 0
    assert [s.split()[:2] for s in said[:2]] == [["✓", "1/2"], ["✓", "2/2"]]
    assert said[2].startswith("1/2 맞음") and said[3].startswith("2/2 맞음")
    assert seen == [
        ("Tokki - 말랑", 1, 2),
        ("Tokki - 나중", 2, 2),
        ("Tokki - 말랑", 1, 2),
        ("Tokki - 나중", 2, 2),
    ]


# ── 명령줄로 넣기: 고른 파일만 받는다


def test_add_shows_first_and_writes_only_when_asked(box, store, capsys):
    root = box()
    assert cli.main(["add", *map(str, files(root))]) == 0
    assert "넣을 곡 1. 넣으려면 --write" in capsys.readouterr().out
    assert store.one("status")["songs"] == 0 and store.usage()["files"] == 0
    assert cli.main(["add", *map(str, files(root)), "--write"]) == 0
    assert "새로 넣음 1, 고침 0, 그대로 0, 실패 0" in capsys.readouterr().out
    assert cli.main(["add", *map(str, files(root)), "--write"]) == 0
    assert "새로 넣음 0, 고침 0, 그대로 1, 실패 0" in capsys.readouterr().out


def test_mismatched_songs_stop_everything(box, store, capsys):
    box()
    box("노래2/나//앨범2///3:00", "나-노래2", 180, None, "앨범2")
    root = box("노래3/다//앨범3///9:00", "다-노래3", 180, "노래3", "앨범3")
    assert cli.main(["add", *map(str, files(root)), "--write"]) == 1
    out = capsys.readouterr().out
    assert "2곡이 안 맞아요. 아직 넣지 않았어요" in out
    assert "✕ 나 - 노래2: 가사가 없어요" in out
    assert "✕ 다 - 노래3: 적은 길이와 mp3 길이가 360.0초 달라요" in out
    assert store.one("status")["songs"] == 0 and store.usage()["files"] == 0


def test_unknown_and_unreadable_files_are_named(box, store, capsys, tmp_path):
    import os

    root = box()
    (root / "소리.wav").write_bytes(b"RIFF")
    os.chmod(root / "말랑.txt", 0)
    try:
        assert cli.main(["add", *map(str, files(root)), "--write"]) == 1
    finally:
        os.chmod(root / "말랑.txt", 0o644)
    out = capsys.readouterr().out
    assert "✕ 소리.wav: mp3, txt, jpg, png만 받아요" in out
    assert f"✕ 말랑.txt: {ingest.NO_READ}" in out
    assert "1곡이 안 맞아요. 아직 넣지 않았어요" in out
    assert store.one("status")["songs"] == 0


def test_art_locked_after_picking_is_a_reason_not_a_crash(box, store):
    import os

    root = box()
    basket = picked(root)
    os.chmod(root / "말랑 - Single.jfif", 0)
    said = []
    try:
        assert cli.ingest(basket, True, said.append) == 1
    finally:
        os.chmod(root / "말랑 - Single.jfif", 0o644)
    assert f"✕ Tokki - 말랑: {ingest.NO_READ}" in said
    assert store.one("status")["songs"] == 0


def exactly(seconds):
    class Exact:
        def __init__(self, _):
            self.info = SimpleNamespace(length=seconds)

    return Exact


@pytest.mark.parametrize(("seconds", "code"), [(263.999, 0), (262.001, 0), (264.0, 1)])
def test_one_second_rule_end_to_end(box, store, monkeypatch, capsys, seconds, code):
    """적은 길이 4:23과 999ms 차이는 들어가고 딱 1초 차이는 넣기 전에 막는다."""
    monkeypatch.setattr(ingest, "MP3", exactly(seconds))
    root = box()
    assert cli.main(["add", *map(str, files(root)), "--write"]) == code
    if code:
        assert "1.0초 달라요" in capsys.readouterr().out
        assert store.one("status")["songs"] == 0
    else:
        assert one(store)["mp3_ms"] == round(seconds * 1000)


def test_existing_song_is_marked_and_changed(box, store):
    root = box()
    assert cli.ingest(picked(root), True, print) == 0
    plan = picked(root).plan(cli.known(store))
    assert plan.songs[0].exists


def test_refused_song_says_our_words_only(box, store, caplog):
    """Worker가 거부한 원문은 기록에만 남고 출력에는 우리 말만 나온다."""
    caplog.set_level(logging.INFO, "ptah")
    root = box(
        line="가\u200b끔/Tokki//말랑 - Single///4:23",
        mp3_name="Tokki-가\u200b끔",
        text="가\u200b끔",
    )
    said = []
    assert cli.ingest(picked(root), True, said.append) == 1
    assert (
        "✕ Tokki - 가\u200b끔: 같은 곡이 이미 있거나"
        " 적은 값이 규칙에 맞지 않아 넣지 않았어요" in said
    )
    assert said[-1] == "새로 넣음 0, 고침 0, 그대로 0, 실패 1"
    [detail] = [r.args[1] for r in caplog.records if "거부함" in r.msg]  # type: ignore[index]
    assert detail and not [line for line in said if str(detail) in line]
    assert store.one("status")["songs"] == 0


# ── 한도(9.8GB)


def test_over_the_limit_puts_nothing_until_allowed(box, store, monkeypatch, capsys):
    box()
    root = box("노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2")
    real = cloud.Store.usage

    def nearly_full(self):
        used = real(self)
        return used | {"bytes": used["block"] - 1000}

    monkeypatch.setattr(cloud.Store, "usage", nearly_full)
    assert cli.main(["add", *map(str, files(root)), "--write"]) == 1
    out = capsys.readouterr().out
    assert "9.8GB를 넘어요" in out and "--over를 붙여 다시 해 주세요" in out
    assert store.one("status")["songs"] == 0 and real(store)["files"] == 0
    assert cli.main(["add", *map(str, files(root)), "--write", "--over"]) == 0
    assert store.one("status")["songs"] == 2


def test_files_already_in_r2_do_not_count_toward_the_limit(box, store, monkeypatch):
    root = box()
    assert cli.ingest(picked(root), True, print) == 0
    real = cloud.Store.usage
    monkeypatch.setattr(
        cloud.Store, "usage", lambda self: real(self) | {"bytes": real(self)["block"]}
    )
    (root / "말랑.txt").write_text("고친 가사", encoding="utf-8")
    assert cli.ingest(picked(root), True, print) == 0  # 올릴 새 파일이 없다
    assert lyrics(store) == ["고친 가사"]


def test_over_from_the_worker_stops_the_rest(box, store, monkeypatch):
    box()
    root = box("노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2")
    real = cloud.Store.put
    calls = []

    def put(self, path, *, over=False):
        calls.append(over)
        if len(calls) == 3 and not over:  # 둘째 곡의 앨범아트
            raise cloud.Over(cloud.OVER)
        return real(self, path, over=over)

    monkeypatch.setattr(cloud.Store, "put", put)
    with pytest.raises(cloud.Over):
        cli.ingest(picked(root), True, print)
    assert store.one("status")["songs"] == 1  # 곡마다 한 묶음이라 앞 곡은 남는다
    calls.clear()
    assert cli.ingest(picked(root), True, print, over=True) == 0
    assert calls and all(calls)
    assert store.one("status")["songs"] == 2


def test_over_is_sent_to_the_worker(tmp_path, monkeypatch):
    """넘겨도 된다고 고르면 Worker에 X-Ptah-Over를 보낸다.

    Worker 쪽은 worker/test/worker.test.ts가 본다.
    """
    sent = []
    s = cloud.Store("http://127.0.0.1:9", "x" * 40)
    monkeypatch.setattr(cloud.Store, "_known", lambda self, key: None)

    def fake(self, method, path, **kw):
        sent.append(kw.get("headers", {}))
        return {"file_key": path.rsplit("/", 1)[1], "size": 1, "mime": "audio/mpeg"}

    monkeypatch.setattr(cloud.Store, "_json", fake)
    sound = tmp_path / "a.mp3"
    sound.write_bytes(mp3(31))
    s.put(sound)
    s.put(sound, over=True)
    s.put_bytes(b"x", over=True)
    assert ["X-Ptah-Over" in h for h in sent] == [False, True, True]
