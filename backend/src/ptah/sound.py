"""두 글이 같은 소리로 읽히는지 본다. 맞춤법을 고쳐도 노래의 소리는 그대로여야 한다.

표준 발음법을 견주는 데 필요한 만큼만 흉내 낸다. 발음 표기를 만드는 도구가 아니다.
"""

import re

_FIRST = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_VOWEL = "ㅏㅔㅑㅖㅓㅔㅕㅖㅗㅘㅞㅞㅛㅜㅝㅞㅟㅠㅡㅢㅣ"  # ㅐ=ㅔ, ㅒ=ㅖ, ㅙ=ㅚ=ㅞ
_LAST = "_ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"

_SPLIT = {"ㄳ": "ㄱㅅ", "ㄵ": "ㄴㅈ", "ㄶ": "ㄴㅎ", "ㄺ": "ㄹㄱ", "ㄻ": "ㄹㅁ"} | {
    "ㄼ": "ㄹㅂ",
    "ㄽ": "ㄹㅅ",
    "ㄾ": "ㄹㅌ",
    "ㄿ": "ㄹㅍ",
    "ㅀ": "ㄹㅎ",
    "ㅄ": "ㅂㅅ",
}
_END = {"ㄲ": "ㄱ", "ㅋ": "ㄱ", "ㅍ": "ㅂ", "ㅎ": "ㄷ"} | dict.fromkeys(
    "ㅅㅆㅈㅊㅌ", "ㄷ"
)
_END_PAIR = {"ㄳ": "ㄱ", "ㄵ": "ㄴ", "ㄶ": "ㄴ", "ㄺ": "ㄱ", "ㄻ": "ㅁ"} | {
    "ㄼ": "ㄹ",
    "ㄽ": "ㄹ",
    "ㄾ": "ㄹ",
    "ㄿ": "ㅂ",
    "ㅀ": "ㄹ",
    "ㅄ": "ㅂ",
}
_BREATH = {"ㄱ": "ㅋ", "ㄷ": "ㅌ", "ㅂ": "ㅍ", "ㅈ": "ㅊ"}
_PLAIN = {"ㄲ": "ㄱ", "ㄸ": "ㄷ", "ㅃ": "ㅂ", "ㅆ": "ㅅ", "ㅉ": "ㅈ"}
_NASAL = {"ㄱ": "ㅇ", "ㄷ": "ㄴ", "ㅂ": "ㅁ"}

# 소리가 조금 달라져도 틀린 표기임이 분명한 것
_KNOWN = (("몇일", "며칠"), ("몇 일", "며칠"), ("어떻해", "어떡해"))
_KNOWN += (("않", "안 "), ("어의없", "어이없"), ("거에요", "거예요"))


def _join(now: list[str], nxt: list[str]) -> None:
    """앞 글자의 받침과 뒤 글자의 첫소리가 만나 바뀌는 소리를 적용한다."""
    last, first, vowel = now[2], nxt[0], nxt[1]
    if first == "ㅎ" and vowel == "ㅣ" and last in "ㄴㄹㅁㅇ":
        first = "ㅇ"  # 곰곰히와 곰곰이
    rest, tail = _SPLIT.get(last, "_" + last)
    if first == "ㅇ" and last not in "_ㅇ":
        moved = "ㅇ" if tail == "ㅎ" else "ㅅ" if tail == "ㅆ" else tail
        if vowel == "ㅣ":
            moved = {"ㄷ": "ㅈ", "ㅌ": "ㅊ"}.get(moved, moved)  # 굳이와 구지
        if tail == "ㅎ" and rest != "_":
            rest, moved = "_", rest  # 않아와 안아
        now[2], nxt[0] = rest, moved
        return
    if tail == "ㅎ" and first in _BREATH:
        now[2], nxt[0] = rest, _BREATH[first]
        return
    end = _END_PAIR.get(last) or _END.get(last, last)
    if first == "ㅎ" and end in _BREATH:
        moved = "ㅈ" if tail == "ㅈ" else end
        now[2] = {"ㄺ": "ㄹ", "ㄼ": "ㄹ", "ㄵ": "ㄴ"}.get(last, "_")
        nxt[0] = "ㅊ" if moved == "ㄷ" and vowel == "ㅣ" else _BREATH[moved]
        return
    if end in "ㄱㄷㅂㄹ":
        first = _PLAIN.get(first, first)  # 할께와 할게
    if first in "ㄴㅁ":
        end = _NASAL.get(end, end)  # 오랫만과 오랜만
    now[2], nxt[0] = end, first


def heard(text: str) -> str:
    """띄어쓰기와 부호를 빼고 들리는 소리로 푼다."""
    out: list[list[str]] = []
    for ch in re.sub(r"[\W_]", "", text).casefold():
        code = ord(ch) - 0xAC00
        if 0 <= code < 11172:
            first, vowel = _FIRST[code // 588], _VOWEL[code % 588 // 28]
            if first != "ㅇ":
                vowel = {"ㅢ": "ㅣ", "ㅖ": "ㅔ"}.get(vowel, vowel)
            elif vowel == "ㅖ" and out and out[-1][1:] == ["ㅣ", "_"]:
                vowel = "ㅔ"  # 이예요와 이에요
            if first in "ㅈㅉㅊ":
                vowel = {"ㅑ": "ㅏ", "ㅕ": "ㅓ", "ㅛ": "ㅗ", "ㅠ": "ㅜ"}.get(
                    vowel, vowel
                )
            out.append([first, vowel, _LAST[code % 28]])
        else:
            out.append([ch])
    for i, now in enumerate(out):
        if len(now) == 1:
            continue
        if i + 1 < len(out) and len(out[i + 1]) == 3:
            _join(now, out[i + 1])
        else:
            now[2] = _END_PAIR.get(now[2]) or _END.get(now[2], now[2])
    return "".join(map("".join, out))


def _marks(text: str) -> str:
    return re.sub(r"[\w\s']", "", text)


def same_sound(before: str, after: str) -> bool:
    """띄어쓰기와 표기만 다르고 소리와 문장부호는 같은가."""
    if _marks(before) != _marks(after):
        return False
    if heard(before) == heard(after):
        return True
    return any(
        wrong in before
        and right in after
        and heard(before.replace(wrong, right)) == heard(after)
        for wrong, right in _KNOWN
    )


def known_fix(before: str, after: str) -> bool:
    """틀린 표기임이 분명한 것(`_KNOWN`)만 고쳤나. 판정자에게 묻지 않아도 된다.

    띄어쓰기까지 그대로 맞아야 한다. 않네와 안네처럼 붙여 쓰면 다른 말일 수 있다.
    """
    return any(
        wrong in before and before.replace(wrong, right) == after
        for wrong, right in _KNOWN
    )
