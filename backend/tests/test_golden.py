"""골든셋과 판정 답 읽기. CI가 사람이 정한 띄어쓰기를 지키는지 본다."""

import pytest

from ptah import golden, judge
from ptah.golden import Pair


def test_spacing_rules_agree_with_people():
    assert golden.spacing_misses(golden.read()) == []


def test_file_round_trip_keeps_the_last_answer(tmp_path):
    path = tmp_path / "golden" / "words.tsv"
    assert golden.read(path) == []
    a, b = Pair("웬지", "왠지", True), Pair("만난게", "만난 게", False)
    golden.write([a, b, Pair("만난게", "만난 게", True)], path)
    assert golden.read(path) == [Pair("만난게", "만난 게", True), a]


def test_misses_and_score():
    pairs = [
        Pair("만난게", "만난 게", True),
        Pair("보고싶어", "보고 싶어", False),  # 규칙이 사람과 다르다
        Pair("웬지", "왠지", True),
        Pair("빛", "빚", False),
    ]
    assert golden.spacing_misses(pairs) == [pairs[1]]
    got = golden.score(pairs, lambda before, after, line: "맞음")
    assert got == {(True, "맞음"): 1, (False, "맞음"): 1}


@pytest.mark.parametrize(
    ("answer", "want"),
    [
        ('{"verdict": "틀림"}', "틀림"),
        ('{"verdict": "아마도"}', "모름"),
        ('{"other": 1}', "모름"),
        ("[]", "모름"),
        ("맞음", "모름"),
        ("", "모름"),
    ],
)
def test_strange_answer_is_unsure(answer, want):
    assert judge.verdict(answer) == want


@pytest.mark.parametrize(
    ("line", "before", "after", "want"),
    [
        ("오늘은 왠지 좋아", "웬지", "왠지", "오늘은 웬지 좋아"),
        ("네가 보고 싶어", "보고시퍼", "보고싶어", "네가 보고시퍼"),
        ("왠지 왠지 좋아", "웬지", "왠지", None),  # 어느 쪽인지 모른다
        ("다른 줄", "웬지", "왠지", None),
    ],
)
def test_undo(line, before, after, want):
    assert judge.undo(line, before, after) == want
