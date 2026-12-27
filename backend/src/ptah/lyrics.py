"""가사 정리 규칙. 같은 글을 넣으면 항상 같은 글이 나온다. 맞춤법은 고치지 않는다."""

import re
import unicodedata

RULE_VERSION = 2  # normalize의 결과가 달라지는 변경을 하면 1 올린다

_HIDDEN = re.compile("[\u200b-\u200f\u2060\ufeff]")
_SPACES = re.compile("[ \t\u00a0\u2000-\u200a\u202f\u3000]+")
_LINE_END = re.compile(r"(?<![.,])[.,]$")  # 말줄임표(...)는 남긴다
_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def normalize(raw: str) -> str:
    """줄바꿈, 공백, 따옴표 모양을 통일하고 줄 끝의 마침표와 쉼표를 뺀다."""
    text = unicodedata.normalize("NFC", raw)
    text = re.sub("\r\n?|\u2028|\u2029|\x0b|\x0c", "\n", text)
    text = _HIDDEN.sub("", text).translate(_QUOTES)
    lines = (_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    text = "\n".join(_LINE_END.sub("", line).rstrip() for line in lines)
    text = re.sub("\n{3,}", "\n\n", text).strip("\n")
    return unicodedata.normalize("NFC", text)


def decode(data: bytes) -> str:
    """메모장이 만들 수 있는 인코딩(UTF-8, UTF-16, ANSI 한글)을 읽는다."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp949")
