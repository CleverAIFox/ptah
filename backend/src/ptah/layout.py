"""가사의 띄어쓰기와 줄을 문법으로 정한다. 모델을 부르지 않아 결과가 늘 같다.

글자는 바꾸지 않는다. 공백과 줄바꿈만 옮긴다. 한국어 분석은 Kiwi가 한다.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection
from functools import cache
from itertools import pairwise
from typing import cast

from kiwipiepy import Kiwi, Token

LAYOUT_VERSION = 4  # 아래 값을 바꾸면 1 올린다

MAX_WIDTH = 16  # 넷플릭스 한국어 자막 기준. 영문, 공백, 부호는 0.5자
MAX_ENGLISH = 21  # 한글이 없는 줄. 넷플릭스 영어 자막 기준 42자
GOOD = (7, 13)  # 이 사이면 손대지 않아도 좋은 폭
SHORT = 6  # 이보다 좁은 줄이 많으면 잘게 쪼개진 가사로 본다
MAX_SHORT_SHARE = 0.4
STANZA = 4  # 빈 줄이 없는 가사를 나눌 때 바라는 줄 수
LONG_STANZA = 12

_HANGUL = re.compile("[가-힣]")
# 이 품사 뒤에서 줄을 바꾸면 얼마나 어색한가. 0이 가장 자연스럽다
_AFTER = {
    "EF": 0, "SF": 0, "SE": 0, "SP": 0.3, "IC": 1, "JKV": 1, "EC": 0.8, "JKQ": 2,
    "JX": 3, "JKB": 3, "JKO": 3, "JKS": 3.5, "ETN": 3, "MAJ": 3, "JC": 4,
    "JKC": 4, "MAG": 5, "JKG": 9, "ETM": 9, "MM": 9,
}  # fmt: skip
_FRESH = {"MAG", "MAJ", "MM", "NP", "IC"}  # 새 말이 시작되는 품사
_BARE = 4.5  # 조사 없는 이름씨와 영어 낱말
_NEVER = 12  # 뒤가 의존 명사나 보조 용언
_KEEP = 2.0  # 원래 줄이 바뀐 자리는 되도록 살린다
_RUN_ON = 2.5  # 문장이 끝났는데 줄을 안 바꾼 것
_ENGLISH_HEAD = {
    "and", "but", "or", "so", "when", "while", "if", "because", "cause", "'cause",
    "that", "i", "i'm", "i'll", "you're", "we", "he", "she", "they",
    "it's", "don't", "oh", "in", "on", "with", "for",
}  # fmt: skip


@cache
def _kiwi() -> Kiwi:
    return Kiwi()


def _tokens(text: str) -> list[Token]:
    return cast("list[Token]", _kiwi().tokenize(text))


def width(line: str) -> float:
    """화면에서 차지하는 폭. 한글은 1, 영문과 공백과 부호는 0.5."""
    wide = sum(unicodedata.east_asian_width(ch) in "WF" for ch in line)
    return wide + (len(line) - wide) / 2


def limit(line: str) -> int:
    """이 줄이 넘지 말아야 할 폭."""
    return MAX_WIDTH if _HANGUL.search(line) else MAX_ENGLISH


def _cuts(line: str) -> set[int]:
    """공백이 글자 몇 개 뒤에 있나."""
    cuts, n = set(), 0
    for word in line.split():
        n += len(word)
        cuts.add(n)
    return cuts


_END = r"(?![가-힣])"
# 분석기가 겁내고 안 붙이지만 답이 하나뿐인 것
_JOIN = [
    (re.compile(r"\b수 밖에" + _END), "수밖에"),
    (re.compile(r"\b오랜 만(?=에|이|인|\s|$)"), "오랜만"),
    (re.compile(r"\b첫 사랑"), "첫사랑"),
    (re.compile(r"\b또 다시" + _END), "또다시"),
    (re.compile(r"\b그 대로" + _END), "그대로"),
    (re.compile(r"\b(너|나|그대|당신|우리) (만[을이은의큼]?|까지)" + _END), r"\1\2"),
    # 그리워 질 때 → 그리워질 때. 한 글자(해 질 때)는 뜻이 달라 두지 않는다
    (
        re.compile(
            r"([가-힣](?:해|워|어|아)) (?=[져졌]|(?:질|진|지는|지고|지면|지네)"
            + _END
            + ")"
        ),
        r"\1",
    ),
]


def _join(line: str) -> str:
    for wrong, right in _JOIN:
        line = wrong.sub(right, line)
    return line


# 원본의 띄어쓰기를 믿고, 아래에 정한 경우만 바꾼다(사용자 지시)
_BOUND = ("J", "E", "XS")  # 앞말에 붙는 조사, 어미, 접사
_STEM_BEFORE_XS = {"NNG", "NNP", "XR"}  # 사랑 해 → 사랑해. 만개 한(만/개)은 아니다
_NNB_BEFORE_XS = {"척", "체", "듯", "뻔", "만"}  # 잠든 척 했어 → 척했어
_NNB = {"수", "거", "것", "줄", "척", "채", "적", "리", "터", "테", "만", "듯", "뻔"}
_COUNTER = {"번", "잔"}  # 한 번, 한 잔
_NUMBER = {
    "한",
    "두",
    "세",
    "네",
    "몇",
    "여러",
    "수십",
    "수백",
    "수천",
}  # 이번은 한 낱말
_PRONOUN = {"나", "너", "저", "내", "네", "니", "우리", "그대", "당신"}
_VX_AFTER = {  # 연결 어미 뒤에서 띄우는 보조 용언
    "지": {"말", "않", "못하"},  # 떠나지 마
    "고": {"싶", "있", "계시"},  # 보고 싶어
    "게": {"하", "되"},  # 짓게 해
    "어야": {"하", "되"},
    "아야": {"하", "되"},
    "나": {"보"},  # 늦었나 봐
    "는가": {"보"},
    "ᆫ가": {"보"},
    "ᆯ까": {"보"},
    "을까": {"보"},
}
_NEW_WORD = {"NNG", "NNP", "NP", "NR", "VV", "VA", "MAG", "IC"}  # 새 말의 첫 품사
_AFTER_NNB = {"VV", "VA", "MAG"}  # 할 수 있어, 것 같아


def _tag(token: Token) -> str:
    return token.tag.split("-")[0]


def _bound(token: Token | None) -> bool:
    return token is not None and (
        _tag(token).startswith(_BOUND) or _tag(token) == "VCP"
    )


def _at(tokens: list[Token], start: int) -> Token | None:
    """이 자리에서 시작하는 첫 형태소."""
    return next((t for t in tokens if t.start == start), None)


def _glues(left: str, right: str, alone: Token | None) -> bool:
    """띄어 쓴 두 어절을 붙일지. 뒤가 조사, 어미, 접사인 것이 확실할 때만."""
    if not (_HANGUL.match(left[-1]) and _HANGUL.match(right[0])) or not _bound(alone):
        return False
    joined = _tokens(left + right)
    head = _at(joined, len(left))
    if head is None or not _bound(head):
        return False
    # 붙인 뒤에도 앞 어절이 같은 낱말로 읽혀야 한다
    mine = _tokens(left)
    if [(t.start, t.form) for t in joined if t.start < len(left)] != [
        (t.start, t.form) for t in mine
    ]:
        return False
    # 나 기도해왔죠: 대명사 뒤는 뒷말만 따로 읽어도 조사나 어미로 시작할 때만 붙인다
    if left in _PRONOUN and not any(t.start == 0 and _bound(t) for t in _tokens(right)):
        return False
    if _tag(head).startswith("XS"):
        last = [t for t in joined if t.start < len(left)][-1]
        return _tag(last) in _STEM_BEFORE_XS or (
            _tag(last) == "NNB" and last.form in _NNB_BEFORE_XS
        )
    return True


def _next(tokens: list[Token], i: int) -> Token | None:
    return tokens[i + 1] if i + 1 < len(tokens) else None


def _counted(number: Token, counter: Token, after: Token | None) -> bool:
    """수 다음의 단위인가. `한번`은 "시험 삼아"일 수 있어 `한번만`일 때만 띄운다."""
    if number.form not in _NUMBER or counter.form not in _COUNTER:
        return False
    if (number.form, counter.form) == ("한", "번"):
        return after is not None and after.form == "만" and after.tag == "JX"
    return True


def _splits(word: str, last: bool = False) -> set[int]:
    """붙어 있는 한 어절에서 띄울 자리. 정해 둔 경우만, 어절을 따로 분석한다.

    last는 줄의 마지막 어절이다. 줄 끝의 `할게`는 `할 게`(할 것이)보다 어미일 때가 많다.
    """
    tokens = _tokens(word)
    cuts = set()
    for i, (before, token) in enumerate(pairwise(tokens), 1):
        at, tag, prev = token.start, _tag(token), _tag(before)
        if not 0 < at < len(word) or at == before.start:
            continue
        if not (_HANGUL.match(word[at - 1]) and _HANGUL.match(word[at])):
            continue
        # 관형형 어미가 받침으로 줄었나(할, 잔). 줄지 않았으면(좋은) 글자가 따로 있다
        shrunk = i >= 2 and tokens[i - 2].start == before.start
        after = tokens[i + 1] if i + 1 < len(tokens) else None
        if last and word[at:] in ("게", "게요", "걸", "걸요") and before.form == "ᆯ":
            continue  # 웃어넘길게
        if prev == "JKB" and before.form == "에" and token.form == "서":
            continue  # 뒤에서야: 에서와 구별하지 못한다
        sure = (
            # 의존 명사: 할 수, 말할 거야, 가진 것
            (tag == "NNB" and token.form in _NNB and prev == "ETM")
            # 두 번, 한 잔, 한 번만
            or (
                token.form in _COUNTER
                and prev in ("MM", "NR")
                and _counted(before, token, after)
            )
            # 다시 한 번만
            or (
                tag == "MM"
                and prev == "MAG"
                and after is not None
                and _counted(token, after, _next(tokens, i + 1))
            )
            # 할 때: 받침으로 줄어든 ㄹ 뒤의 이름씨. 잔물(잘+ㄴ)처럼 ㄴ은 낱말일 수 있다
            or (prev == "ETM" and shrunk and before.form == "ᆯ" and tag == "NNG")
            # 좋은 사람: 줄지 않은 관형형 어미 뒤의 새 말
            or (prev == "ETM" and not shrunk and tag in _NEW_WORD)
            # 난 너를: 조사 뒤의 새 말
            or (prev.startswith("J") and tag in _NEW_WORD)
            # 보조 용언: 떠나지 마, 보고 싶어, 늦었나 봐
            or (
                tag == "VX"
                and prev in ("EC", "EF")
                and token.form in _VX_AFTER.get(before.form, ())
            )
            # 안 돼
            or (before.form == "안" and prev == "MAG" and token.form == "되")
            # 할 수 있어, 것 같아
            or (prev == "NNB" and before.form in _NNB and tag in _AFTER_NNB)
            # 바보 같은
            or (token.form == "같" and tag == "VA" and prev in ("NNG", "NNP", "NP"))
        )
        if sure:
            cuts.add(at)
    return cuts


def space(line: str, keep: Collection[str] = ()) -> str:
    """띄어쓰기를 고친다. 글자는 바꾸지 않는다.

    원본의 띄어쓰기를 믿고 확실할 때만 바꾼다.
    - 띄어 쓴 곳은 뒤가 조사, 어미, 접사인 것이 확실할 때만 붙인다(너 를 → 너를).
    - 붙은 말은 정해 둔 경우만 띄운다. 의존 명사, 보조 용언, 안 돼, 조사나 관형형
      뒤에서 새 말이 시작될 때다. 어미, 조사, 합성어는 쪼개지 않는다.
    """
    if not _HANGUL.search(line):
        return line
    line = _join(line)
    alone = _tokens(line)
    words: list[str] = []
    at = 0
    for word in line.split(" "):
        start = line.index(word, at) if word else at
        at = start + len(word)
        if words and word and _glues(words[-1], word, _at(alone, start)):
            words[-1] += word
        else:
            words.append(word)
    out = []
    for n, word in enumerate(words, 1):
        cuts = _splits(word, n == len(words)) if _HANGUL.search(word) else set()
        out.append("".join(ch + " " * (n in cuts) for n, ch in enumerate(word, 1)))
    text = _join(" ".join(out))
    for word in keep:  # 사람이 정한 말은 그 모양으로 둔다
        if bare := re.sub(r"\s", "", word):
            text = re.sub(r"\s*".join(map(re.escape, bare)), lambda _, w=word: w, text)
    return text


def _awkward(words: list[str]) -> list[float]:
    """낱말마다, 그 뒤에서 줄을 바꾸면 얼마나 어색한가."""
    text = " ".join(words)
    tokens = _tokens(text)
    costs, at = [], 0
    for word, after in zip(words, [*words[1:], ""], strict=True):
        end = at + len(word)
        last = [t for t in tokens if at <= t.start < end]
        head = next((t for t in tokens if t.start >= end), None)
        tag = last[-1].tag.split("-")[0] if last else "SL"
        cost = _AFTER.get(tag, _BARE)
        if head is not None and head.tag.split("-")[0] in ("NNB", "VX", "VCN"):
            cost = _NEVER
        elif not _HANGUL.search(word):
            new = after[:1].isupper() and after.lower() not in _ENGLISH_HEAD
            if new or re.search(r"[,.!?]$", word):
                cost = 0.3
            elif _HANGUL.search(after):
                cost = 0.5
            elif after.lower() in _ENGLISH_HEAD:
                cost = 1.5
        elif after and not _HANGUL.search(after) and cost > 1.5 and cost < 9:
            cost = 1.5  # 한국어에서 영어로 넘어가는 자리
        elif cost == _BARE and head is not None and head.tag in _FRESH:
            cost = 2.5  # 골목길 / 자꾸만
        costs.append(cost)
        at = end + 1
    return costs


def _fit(line: str) -> float:
    """폭이 읽기 좋은 데서 얼마나 벗어났나."""
    w = width(line) * (1 if _HANGUL.search(line) else MAX_WIDTH / MAX_ENGLISH)
    low, high = GOOD
    if w < low:
        return (low - w) * 0.9
    return max(0, w - high) * 1.2 + max(0, w - MAX_WIDTH) * 30


def _best[T](count: int, cost: Callable[[int, int], float]) -> list[tuple[int, int]]:
    """0~count를 이어지는 조각으로 나누는 방법 중 합이 가장 작은 것."""
    total = [0.0] + [float("inf")] * count
    came = [0] * (count + 1)
    for end in range(1, count + 1):
        for start in range(max(0, end - 24), end):
            now = total[start] + cost(start, end)
            if now < total[end]:
                total[end], came[end] = now, start
    cuts, end = [], count
    while end:
        cuts.append((came[end], end))
        end = came[end]
    return cuts[::-1]


def _too_long(lines: list[str]) -> bool:
    return any(width(ln) > limit(ln) and " " in ln for ln in lines)


def _chopped(lines: list[str]) -> bool:
    return sum(width(ln) < SHORT for ln in lines) > len(lines) * MAX_SHORT_SHARE


def _relay(lines: list[str]) -> list[str]:
    """한 연의 줄을 다시 나눈다. 원래 줄이 바뀐 자리는 되도록 살린다."""
    words: list[str] = []
    kept = set()
    joined = space(" ".join(lines)).split()
    # 띄어쓰기를 고친 뒤에도 원래 줄이 끝난 자리를 글자 수로 찾는다
    ends, n = set(), 0
    for ln in lines:
        n += len(ln.replace(" ", ""))
        ends.add(n)
    n = 0
    for word in joined:
        words.append(word)
        n += len(word)
        if n in ends:
            kept.add(len(words))
    awkward = _awkward(words)
    for i in kept - {len(words)}:
        # 영어 줄이 끝나고 대문자로 새 줄이 시작하던 자리
        if words[i][:1].isupper() and not _HANGUL.search(words[i - 1]):
            awkward[i - 1] = 0

    def cost(start: int, end: int) -> float:
        inside = range(start + 1, end)
        value = _fit(" ".join(words[start:end]))
        value += sum(_RUN_ON for i in inside if awkward[i - 1] == 0)
        value += sum(_KEEP for i in inside if i in kept)
        if end < len(words):
            value += awkward[end - 1]
        return value

    return [" ".join(words[a:b]) for a, b in _best(len(words), cost)]


def _stanzas(lines: list[str]) -> list[list[str]]:
    """빈 줄 없이 길게 이어진 가사를 연으로 나눈다. 되풀이되는 곳을 실마리로 쓴다."""
    keys = [re.sub(r"[\W_]", "", ln) for ln in lines]
    many = Counter(keys)
    heads = set()  # 되풀이되는 덩어리의 첫 줄과 그다음 줄
    for i, key in enumerate(keys):
        again = many[key] > 1
        before = i > 0 and many[keys[i - 1]] > 1
        if again != before:
            heads.add(i)
    ends = [_awkward(ln.split())[-1] for ln in lines]

    def cost(start: int, end: int) -> float:
        size = end - start
        value = abs(size - STANZA) * 1.0 + (6 if size == 1 else 0)
        value += max(0, size - 8) * 3
        value += sum(3 for i in range(start + 1, end) if i in heads)
        if end < len(lines) and end not in heads:
            value += min(ends[end - 1], 4)
        return value

    return [lines[a:b] for a, b in _best(len(lines), cost)]


def lay_out(text: str) -> str:
    """띄어쓰기를 고치고, 읽기 나쁜 연만 줄을 다시 나눈다."""
    if not text:
        return ""
    parts = [part.split("\n") for part in text.split("\n\n")]
    # 줄마다 빈 줄을 넣은 가사는 빈 줄을 줄바꿈으로 본다
    if len(parts) > 3 and sum(len(p) == 1 for p in parts) > len(parts) * 0.7:
        parts = [[ln for p in parts for ln in p]]
    # 잘게 끊은 가사인지는 곡 전체로 본다. 짧은 연 하나는 일부러 그런 것일 수 있다
    chopped = _chopped([ln for part in parts for ln in part])
    laid = []
    for part in parts:
        spaced = [space(ln) for ln in part]
        if chopped or _too_long(spaced):
            spaced = _relay(part)
        laid.append(spaced)
    out = [
        piece
        for part in laid
        for piece in (_stanzas(part) if len(part) > LONG_STANZA else [part])
    ]
    return "\n\n".join("\n".join(part) for part in out)
