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
        ("잠든척했어", "잠든 척했어"),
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


def test_helper_verbs_after_a_or_eo_keep_the_original():
    """-아/어 뒤의 보조 용언은 붙여도 띄어도 맞다. 원본대로 둔다."""
    for line in ("안아 줘", "안아줘", "기다려 줘", "기다려줘"):
        assert space(line) == line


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


# ── 원본을 믿는다: 확실할 때만 바꾼다(사용자 지시). 낱말과 지어낸 줄만 쓴다


@pytest.mark.parametrize(
    "line",
    [
        # 어미와 조사는 쪼개지 않는다
        "그런 건 없잖아",
        "있잖아, 우리 둘이",
        "너도 알잖아",
        "그것도 없잖니",
        "다 털어놨잖아",
        "너는 햇살이잖니",
        "행복이랬잖아",
        "나 너뿐인걸요",
        "나는요 그래요",
        "손을 뻗어요",
        "나를 감싸네",
        "지나간 거라지만",
        "꽃이 된단다",
        "이유가 많단다",
        "바람이 불어온대도",
        "잘 지내는가요",
        "가지는 않노라시던",
        "엉성히 돌아",
        "말할 수 없는데",
        "왜 없는지 몰라",
        "여기 있을게",
        "다 고칠게",
        "보고픈 얼굴",
        "하고픈 말",
        "꼭 전하고파",
        "하아아아아아아아",
        # 한 낱말로 온전하면 쪼개지 않는다
        "이별을 말해",
        "이별이 와",
        "그대 곁에",
        "그대가 좋아",
        "내게 와",
        "제발 가지 마",
        "아쉽게 끝나",
        "안쓰러 보여",
        "남자다 이제",
        "남잘 만났어",
        "내비는 먹통",
        "말을 않네",
        "홀로이 앉아",
        "개여울에 나와",
        "잔물이 흘러",
        "가식걸 같아",
        "강남스타일 좋아",
        # 합성어는 쪼개지 않는다
        "그때 그 노래",
        "그때가 오면",
        "그날까지 기다려",
        "그날의 밤",
        "어느새 겨울",
        "어느샌가 사라져",
        "오래전 일이야",
        "아무것도 몰라",
        "한순간에도 너를",
        "꿈속에라도 만나",
        "마음속으로 불러",
        "가을밤 하늘",
        "밤하늘 보며",
        "봄기운이 좋아",
        "비바람만 불어",
        "하루의 끝자락",
        "큰아빠도 웃어",
        "살맛은 나",
        "아무 말 말하지 마",
        "잘생긴 얼굴",
        "가슴이 벅차오르다",
        "바래다주던 길",
        "상처받았다고 말해",
        "열받게 하지 마",
        "함께할 수 있다면",
        "십일월 초겨울에",
        # 원본에서 띄어 쓴 말은 조사, 어미, 접사가 확실할 때만 붙인다
        "나 기도해왔죠",
        "멀어만 지는 꿈",
        "웃어 난 몰라",
        "지쳐 나 잠들어",
        "그대가 들려 나 보여",
        "다른 사랑 찾아가 버린",
        "만개 한 꽃",
        # 두 번째로 읽고 찾은 것
        "이번 주말에 가자",
        "긴 밤을 나 기도해왔어",
        "보낸 뒤에서야 알았어",
        "이젠 다 웃어넘길게",
        "내가 다 해줄게",
        "보고플 뿐인데",  # 처음 세 곡에서 틀리게 띄었던 말
        "그땐 몰랐어",
        # 한번은 "시험 삼아"일 수 있어 횟수가 분명할 때만 띄운다(사용자 지시)
        "한번 해 볼까",
        "한번은 웃어",
        "한번쯤은 생각해",
        "다시한번 말해",
        "한번 더 안아",
    ],
)
def test_trusts_the_original(line):
    assert space(line) == line


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("할수 있어", "할 수 있어"),  # 의존 명사
        ("다시 한번만", "다시 한 번만"),
        ("말할거야", "말할 거야"),
        ("볼때마다", "볼 때마다"),
        ("가진것같아", "가진 것 같아"),
        ("떠나지마", "떠나지 마"),  # 보조 용언
        ("보고싶어", "보고 싶어"),
        ("늦었나봐", "늦었나 봐"),
        ("정말 안돼", "정말 안 돼"),
        ("좋은사람", "좋은 사람"),  # 관형형과 조사 뒤의 새 말
        ("난너를", "난 너를"),
        ("견딜만해", "견딜 만해"),
        ("거짓말 이라도", "거짓말이라도"),  # 띄운 조사는 붙인다
        ("너 를 보면", "너를 보면"),
        ("또 다시", "또다시"),
        ("다시한번만", "다시 한 번만"),
        ("바랄게 없어요", "바랄 게 없어요"),
        ("한번만 더", "한 번만 더"),  # 횟수가 분명한 것
        ("수백번 불러", "수백 번 불러"),
        ("두번 다시", "두 번 다시"),
    ],
)
def test_changes_only_what_is_sure(before, after):
    assert space(before) == after
