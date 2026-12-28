"""Gemma가 고친 말을 판정하고 되돌리기까지."""

import pytest
from fakes import songs, spelling

from ptah import cli, finish, golden, register
from ptah.judge import judge_all

pytestmark = pytest.mark.usefixtures("stamped")
FIX = (("웬지", "왠지"), ("할께", "할게"))


@pytest.fixture
def polished(store, box):
    root = box(words="오늘은 웬지 좋아\n내가 먼저 할께")
    for song in songs(root):
        register.save(store, song)
    list(register.polish_all(store, spelling(*FIX), "m"))
    return root


def lyrics(store):
    return store.one("lyrics_of", track_id=1)["lyrics"]


def test_wrong_fix_is_undone_and_mp3_waits_for_every_verdict(store, polished):
    seen = []

    def judge(before, after, line):
        seen.append((before, after, line))
        return "틀림" if before == "웬지" else "맞음"

    assert list(finish.finish_all(store)) == []
    todo = judge_all(store, judge)
    assert next(todo).verdict == "틀림"
    assert list(finish.finish_all(store)) == []  # 하나 남았다
    list(todo)
    assert seen[0] == ("웬지", "왠지", "오늘은 왠지 좋아")
    assert lyrics(store) == "오늘은 웬지 좋아\n내가 먼저 할게"
    assert [m.did for m in finish.finish_all(store)] == ["만듦"]
    assert list(judge_all(store, judge)) == []
    assert [c.before for c in register.changes(store)] == ["할께"]


def test_unsure_stays_and_comes_first(store, polished):
    list(judge_all(store, lambda b, a, _: "모름" if b == "할께" else "맞음"))
    assert "할게" in lyrics(store)
    found = register.changes(store)
    assert [(c.before, c.unsure) for c in found] == [("할께", True), ("웬지", False)]


def test_new_judge_prompt_starts_over(store, polished, monkeypatch):
    list(judge_all(store, lambda *_: "틀림"))
    monkeypatch.setattr(register, "JUDGE_VERSION", 99)
    assert len(list(register.polish_all(store, spelling(*FIX), "m"))) == 1
    assert "왠지" in lyrics(store)


def test_label_writes_pairs_without_the_line(
    store, polished, monkeypatch, tmp_path, capsys
):
    list(judge_all(store, lambda *_: "맞음"))
    path = tmp_path / "words.tsv"
    monkeypatch.setattr(golden.read, "__defaults__", (path,))
    monkeypatch.setattr(golden.write, "__defaults__", (path,))
    answers = iter(["o", "x"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert cli.main(["label"]) == 0
    assert path.read_text("utf-8").splitlines() == [
        "웬지\t왠지\t맞음",
        "할께\t할게\t틀림",
    ]
    assert "오늘은" not in path.read_text("utf-8")
    assert cli.main(["label"]) == 0  # 답한 것은 다시 묻지 않는다
    assert "0개 더함" in capsys.readouterr().out


def test_wrong_fix_that_cannot_be_placed_becomes_unsure(store, box):
    root = box(words="웬지 오늘은 왠지 좋아")  # 고치고 나면 같은 말이 둘이다
    for song in songs(root):
        register.save(store, song)
    list(register.polish_all(store, spelling(("웬지", "왠지")), "m"))
    before = lyrics(store)
    assert [j.verdict for j in judge_all(store, lambda *_: "틀림")] == ["모름"]
    assert lyrics(store) == before
