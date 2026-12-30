"""가수와 앨범 이름을 견주는 규칙(ADR-0015).

- 여러 명은 `, `로 나눈다(`가, 나`). 나눈 한 명씩 견주고,
  맞지 않은 사람과 순서는 그대로 둔다.
- 표기 열쇠(`spelling`)는 대소문자와 띄어쓰기만 없앤다.
  이것이 같으면 같은 이름의 다른 표기다.
- 별칭 열쇠(`alias_key`)는 `ingest.key`(공백, 금지 문자, 대소문자,
  자모 분리 차이를 없앰)에 파이썬 `str.lower`를 더한다.
  DB의 `artist_alias.alias_key`는 이것이다(대문자가 없는지만 본다).
- `가나(GANA)`처럼 괄호 안에 다른 이름이 있으면
  밖과 안을 따로 견줄 수 있다(`sides`).
"""

from __future__ import annotations

import re
import unicodedata

from .ingest import key

SEP = ", "
_SPACE = re.compile(r"\s+")
_PAREN = re.compile(r"^(?P<out>.+?)\s*\((?P<in>[^()]+)\)$")


def people(artist: str) -> list[str]:
    """`가, 나`를 사람마다. 빈 조각은 뺀다."""
    return [p.strip() for p in artist.split(SEP) if p.strip()]


def join(names: list[str]) -> str:
    """사람들을 다시 한 칸으로."""
    return SEP.join(names)


def spelling(name: str) -> str:
    """대소문자와 띄어쓰기만 없앤 열쇠. 같으면 같은 이름의 다른 표기다."""
    return _SPACE.sub("", unicodedata.normalize("NFC", name)).casefold()


def alias_key(name: str) -> str:
    """별칭 표의 열쇠(`artist_alias.alias_key`)."""
    return key(name).lower()


def sides(name: str) -> list[str]:
    """`가나(GANA)`의 밖과 안. 괄호가 없으면 빈 목록."""
    m = _PAREN.match(name.strip())
    if not m:
        return []
    return [m["out"].strip(), m["in"].strip()]
