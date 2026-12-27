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

LAYOUT_VERSION = 1  # 아래 값을 바꾸면 1 올린다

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


def space(line: str, keep: Collection[str] = ()) -> str:
    """띄어쓰기를 고친다. 글자는 바꾸지 않는다.

    Kiwi의 답에서 두 가지만 다르게 한다. 둘 다 맞춤법이 허용하는 모양이다.
    - 이미 띄어 쓴 곳은 뒤가 조사, 어미, 접사일 때만 붙인다.
    - `안아 줘`처럼 -아/어 뒤의 보조 용언은 앞말이 두 글자까지면 붙이고(안아줘),
      길면 띄운다(기다려 줘). 한 곡 안에서 늘 같게 하려는 것이다.
    """
    if not _HANGUL.search(line):
        return line
    line = _join(line)
    guess = cast("str", _kiwi().space(line))
    letters = re.sub(r"\s", "", line)
    if re.sub(r"\s", "", guess) != letters:
        return line
    mine, cuts = _cuts(line), _cuts(guess)
    # 띄어 쓴 글로 다시 분석해야 자리와 품사가 맞는다
    places = [m.start() for m in re.finditer(r"\S", guess)]
    index = {place: n for n, place in enumerate(places)}
    tokens = _tokens(guess)
    starts = {index[t.start]: t for t in reversed(tokens) if t.start in index}
    for at in mine - cuts:
        token = starts.get(at)
        glued = token is None or token.tag[0] in "JE" or token.tag[:2] == "XS"
        if not glued:
            cuts.add(at)
    for before, token in pairwise(tokens):
        at = index.get(token.start)
        if at is None or token.tag.split("-")[0] != "VX":
            continue
        if before.tag != "EC":
            cuts.add(at)
        elif before.form not in ("어", "아"):
            if before.form[-1:] != "어" or before.form == "어야":
                cuts.add(at)
        elif token.form == "있":
            cuts.add(at)  # 서 있을게
        elif token.form not in ("지", "하"):
            head = max((c for c in cuts if c < at), default=0)
            stem = letters[head:at]
            (cuts.discard if len(stem) <= 2 else cuts.add)(at)
    out = "".join(ch + " " * (n in cuts) for n, ch in enumerate(letters, 1))
    # 부호와 영어 둘레의 공백은 사람이 쓴 대로 둔다
    out = _keep_marks(line, out.strip())
    out = _join(out)
    for word in keep:  # 사람이 정한 말은 그 모양으로 둔다
        if bare := re.sub(r"\s", "", word):
            out = re.sub(r"\s*".join(map(re.escape, bare)), lambda _, w=word: w, out)
    return out


def _keep_marks(line: str, fixed: str) -> str:
    """한글 사이가 아닌 공백은 원래대로."""
    mine, cuts = _cuts(line), _cuts(fixed)
    letters = re.sub(r"\s", "", line)
    for at in range(1, len(letters)):
        both = _HANGUL.match(letters[at - 1]) and _HANGUL.match(letters[at])
        if not both:
            (cuts.add if at in mine else cuts.discard)(at)
    return "".join(ch + " " * (n in cuts) for n, ch in enumerate(letters, 1)).strip()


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
