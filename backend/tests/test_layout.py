"""띄어쓰기와 줄 나누기 시험. 가사는 모두 지어낸 글이다."""

import re

import pytest

from ptah.layout import lay_out, limit, space, width

LONG = (
    "창밖에 비가 내리면 우산도 없이 걷던 그 골목길이 자꾸만 생각나"
    " 너를 만난게 어제 같은데 벌써 겨울이 왔어"
)
LONG_OK = (
    "창밖에 비가 내리면\n우산도 없이 걷던 그 골목길이\n자꾸만 생각나\n"
    "너를 만난 게 어제 같은데\n벌써 겨울이 왔어"
)
CHOPPED = "창밖에\n비가 내려\n우산도\n없이\n걷던 그\n골목길\n자꾸만\n생각나"
CHOPPED_OK = "창밖에 비가 내려\n우산도 없이 걷던 그 골목길\n자꾸만 생각나"
VERSE = ["아침이 밝아오면 눈을 떠", "네가 없는 방이 낯설어"] + [
    "커피 한 잔을 내려놓고",
    "멍하니 창밖을 봐",
]
CHORUS = ["돌아와 줘 나에게로", "기다리고 있을게"] + [
    "언제까지나 여기서",
    "너만을 기다릴게",
]
SECOND = ["낙엽이 지는 거리를 지나", "함께 걷던 길을 걸어"] + [
    "바람이 차가워질수록",
    "네 생각이 깊어져",
]


def letters(text):
    return re.sub(r"\s", "", text)


# ── 띄어쓰기


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("너를만난게어제같은데", "너를 만난 게 어제 같은데"),
        ("할 수있 어", "할 수 있어"),
        ("널 보고싶어", "널 보고 싶어"),
        ("먹고싶은것도많아", "먹고 싶은 것도 많아"),
        ("잊어야하는데", "잊어야 하는데"),
        ("가지말라고 했잖아", "가지 말라고 했잖아"),
        ("울 지마", "울지 마"),
        ("사랑 해", "사랑해"),
        ("너 를 보면", "너를 보면"),
        ("떠날 수 밖에", "떠날 수밖에"),
        ("떠날수밖에없어", "떠날 수밖에 없어"),
        ("그럴수 밖에", "그럴 수밖에"),
        ("정말 오랜 만이야", "정말 오랜만이야"),
        ("너 만을 사랑해", "너만을 사랑해"),
        ("그리워 질 때", "그리워질 때"),
        ("점점 희미해 져 가", "점점 희미해져 가"),
        ("잠든척 했어", "잠든 척했어"),
    ],
)
def test_wrong_spacing(before, after):
    assert space(before) == space(after) == after


@pytest.mark.parametrize(
    "line",
    [
        "바라보기만 했어",
        "커피를 내려놓고",
        "아침이 밝아오면",
        "그 자리에 서 있을게",
        "좋아하나 봐",
        "니가 설레임을 알아",
        "못 다한 말",
        "해 질 녘에 너 만나러 가",
        "우산 수가 많아",
        "네가 좋아 진짜로",
        "나도 몰라 지금 어디야",
        "너를 본 지 3년 만에",
        "I just wanna  be",
        "Baby, 너를 사랑해 (정말)",
        "♡ 너와 나 ~ 둘이서",
    ],
)
def test_right_spacing_is_left_alone(line):
    assert space(line) == line


def test_helper_verbs_look_the_same_every_time():
    assert space("안아 줘") == space("안아줘") == "안아줘"
    assert space("기다려 줘") == space("기다려줘") == "기다려 줘"


def test_kept_spacing():
    assert space("술 한잔에 널 잊어") == "술 한 잔에 널 잊어"
    assert space("술 한잔에 널 잊어", ["한잔"]) == "술 한잔에 널 잊어"
    assert space("안아줘", ["안아 줘"]) == "안아 줘"


# ── 줄


@pytest.mark.parametrize(("raw", "good"), [(LONG, LONG_OK), (CHOPPED, CHOPPED_OK)])
def test_long_and_chopped_lyrics(raw, good):
    assert lay_out(raw) == good


@pytest.mark.parametrize(
    "text",
    [
        LONG_OK,
        "창밖에 비가 내리면\n우산도 없이 걷던\n\n너를 만난 게\n어제 같은데",
        "가지 마\n제발\n\n우산도 없이 걷던 골목길\n자꾸만 생각나\n너를 만난 그날",
        "",
    ],
)
def test_readable_lyrics_are_left_alone(text):
    assert lay_out(text) == text


def test_only_the_bad_stanza_changes():
    good = "너를 만난 게\n어제 같은데"
    assert lay_out(f"{good}\n\n{LONG}") == f"{good}\n\n{LONG_OK}"


def test_mixed_english():
    text = "I just wanna be with you 오늘 밤도 너를 생각해 baby don't let me go"
    assert lay_out(text) == (
        "I just wanna be with you\n오늘 밤도 너를 생각해\nbaby don't let me go"
    )


def test_line_starting_with_capital_is_kept():
    text = "오늘 밤도 너를 생각해 내 손을 놓지 말아줘 oh my love\nTell me why you left"
    assert lay_out(text).endswith("oh my love\nTell me why you left")


def test_song_without_blank_lines_is_split_at_repeats():
    text = "\n".join(VERSE + CHORUS + SECOND + CHORUS)
    want = "\n\n".join("\n".join(p) for p in (VERSE, CHORUS, SECOND, CHORUS))
    assert lay_out(text) == want


def test_blank_line_after_every_line_is_not_a_stanza():
    assert lay_out("\n\n".join(VERSE)) == "\n".join(VERSE)


@pytest.mark.parametrize("raw", [LONG, CHOPPED, "\n".join(VERSE * 5), LONG * 3])
def test_letters_never_change_and_twice_is_the_same(raw):
    once = lay_out(raw)
    assert letters(once) == letters(raw) and lay_out(once) == once
    assert all(width(ln) <= limit(ln) for ln in once.split("\n"))


def test_word_wider_than_a_line_is_kept_whole():
    word = "a" * 50
    assert word in lay_out(f"그대여 {word} 돌아와 줘").split("\n")


def test_line_over_16_is_split_and_16_is_not():
    rest = "\n자꾸만 생각나는 밤\n너를 만난 그날처럼"
    fits = "우산도 없이 걷던 그 골목길이요"
    assert width(fits) <= 16 and lay_out(fits + rest) == fits + rest
    over = "우산도 없이 둘이 걷던 그 골목길이"
    assert 16 < width(over) < 19 and lay_out(over + rest).count("\n") == 3


def test_width():
    assert (width("가나다"), width("abcd"), width("가 a")) == (3, 2, 2)
