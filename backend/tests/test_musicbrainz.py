"""MusicBrainz로 가수 후보 찾기 시험. 진짜 MusicBrainz에는 닿지 않는다(가짜 fetch)."""

import threading
import urllib.error
from pathlib import Path
from typing import Any

from test_classify import folder, known, new_song, shelf

from ptah import classify, musicbrainz
from ptah.classify import Answers, Heard, sort
from ptah.musicbrainz import Lookup, names_for

RESULT: dict[str, Any] = {
    "artists": [
        {"name": "가나", "aliases": [{"name": "GANA"}, {"name": "Gana Band"}]},
        {"name": "GANAS", "aliases": [{"name": "가나스"}]},  # 점수는 높아도 다른 이름
    ]
}


def test_only_exact_names_or_aliases_count() -> None:
    assert names_for("gana", RESULT) == ["가나", "GANA", "Gana Band"]
    assert names_for("가 나", RESULT) == ["가나", "GANA", "Gana Band"]
    assert names_for("GAN", RESULT) == []


def test_agent_names_the_app_and_the_repository() -> None:
    assert musicbrainz.agent() == "Ptah/dev ( https://github.com/CleverAIFox/ptah )"


def test_lookup_runs_behind_and_spaces_requests() -> None:
    asked: list[tuple[str, float]] = []
    now = [0.0]

    def fetch(name: str) -> dict[str, Any]:
        asked.append((name, now[0]))
        return RESULT

    def sleep(s: float) -> None:
        now[0] += s

    look = Lookup(fetch, gap=1.0, clock=lambda: now[0], sleep=sleep)
    assert look.get("GANA") is None and look.get("다른") is None  # 기다리지 않는다
    assert look.get("gana") is None  # 같은 이름은 다시 묻지 않는다
    look.wait()
    assert [n for n, _ in asked] == ["GANA", "다른"]
    assert asked[1][1] - asked[0][1] >= 1.0  # 1초에 한 번을 넘지 않는다
    assert look.get("GANA") == ["가나", "GANA", "Gana Band"]
    assert look.ticks == 2 and look.progress(0) is None


def test_failures_give_no_candidates() -> None:
    def broken(name: str) -> dict[str, Any]:
        if name == "503":
            raise urllib.error.HTTPError("u", 503, "busy", {}, None)  # type: ignore[arg-type]
        if name == "느림":
            raise TimeoutError
        raise ConnectionError

    look = Lookup(broken, gap=0)
    for n in ("503", "느림", "끊김"):
        look.get(n)
    look.wait()
    assert [look.get(n) for n in ("503", "느림", "끊김")] == [[], [], []]


def test_candidate_asks_but_never_merges(tmp_path: Path) -> None:
    line, f = new_song("셋", "GANA")
    b = folder(tmp_path, [line], f)
    s = shelf(known(1, "가", "가나"))
    look = Lookup(lambda name: RESULT, gap=0)
    ears = lambda p: Heard(180, "새", False)  # noqa: E731
    done = sort(b.plan(), s, Answers(), ears, look.get)
    assert done.waiting == 1 and done.ready  # 확인 중이어도 막지 않는다
    assert look.progress(done.waiting) == {"done": 0, "total": 1}
    look.wait()
    done = sort(b.plan(), s, Answers(b.picks, b.kept), ears, look.get)
    q = next(q for q in done.rows[0].questions if q.kind == "artist")
    assert done.rows[0].entry is not None and done.rows[0].entry.artist == "GANA"
    assert not done.ready and [v for v, _ in q.options][0] == "가나"
    b.answer(q.id, "가나")
    done = sort(b.plan(), s, Answers(b.picks, b.kept), ears, look.get)
    assert done.rows[0].entry is not None and done.rows[0].entry.artist == "가나"


def test_slow_musicbrainz_does_not_hold_adding(tmp_path: Path) -> None:
    gate = threading.Event()

    def slow(name: str) -> dict[str, Any]:
        gate.wait(5)
        return RESULT

    line, f = new_song("셋", "GANA")
    look = Lookup(slow, gap=0)
    done = sort(
        folder(tmp_path, [line], f).plan(),
        shelf(known(1, "가", "가나")),
        Answers(),
        lambda p: Heard(180, "새", False),
        look.get,
    )
    assert done.ready and done.waiting == 1
    gate.set()
    look.wait()


def test_tests_never_reach_the_real_service() -> None:
    assert Lookup(gap=0).look("가나") == []  # conftest가 진짜 fetch를 막았다
    assert classify.no_hints("가나") == []
