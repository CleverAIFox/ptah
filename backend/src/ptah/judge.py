"""Gemma가 고친 말이 맞는지 다른 회사의 모델에게 묻는다.

고친 모델이 자기 답을 판정하지 않게 한다. 판정자는 도구 없이 고친 말과 그 줄만 본다.
틀림이면 되돌리고, 모름이면 그대로 두고 사람에게 보여 준다.
"""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import psycopg

from .layout import space

JUDGE_VERSION = 1  # 지시문을 바꾸면 1 올린다
VERDICTS = ("맞음", "틀림", "모름")

PROMPT = """너는 한국어 노래 가사의 교정을 검사하는 판정자다.
`전`을 `후`로 고친 것이 맞는지 판정한다. `줄`은 고친 뒤의 가사 한 줄이다.
- 맞음: `전`은 맞춤법이 틀렸고 `후`가 바른 표기다.
- 틀림: `전`이 이미 바르거나, `후`가 틀렸거나, 뜻이 다른 말이 됐다.
- 모름: 확실하지 않다. 짐작하지 말고 모름을 고른다.
- 사투리, 줄임말, 늘여 부른 소리를 표준어로 바꾼 것은 틀림이다."""

SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": list(VERDICTS)}},
    "required": ["verdict"],
}

type Judge = Callable[[str, str, str], str]  # (전, 후, 줄) -> 판정


def question(before: str, after: str, line: str) -> str:
    """판정자에게 보낼 글."""
    return f"전: {before}\n후: {after}\n줄: {line}"


def verdict(answer: str) -> str:
    """모델의 답에서 판정을 읽는다. 못 읽으면 모름이다."""
    try:
        found = json.loads(answer)["verdict"]
    except ValueError, KeyError, TypeError:
        return "모름"
    return found if found in VERDICTS else "모름"


def undo(line: str, before: str, after: str) -> str | None:
    """줄에서 고친 말을 원래대로 돌린다. 자리가 하나로 정해지지 않으면 None."""
    bare = "".join(line.split())
    want = "".join(after.split())
    if not want or bare.count(want) != 1:
        return None
    start = bare.index(want)
    places = [i for i, ch in enumerate(line) if not ch.isspace()]
    left, right = places[start], places[start + len(want) - 1] + 1
    return line[:left] + before + line[right:]


@dataclass(frozen=True)
class Judged:
    """판정 하나."""

    name: str
    before: str
    after: str
    verdict: str


_WAITING = """
SELECT t.track_id, artist || ' - ' || title, e.line_no, e.before, e.after
FROM lyrics_edit e JOIN track t USING (track_id)
WHERE e.applied AND e.verdict IS NULL
ORDER BY t.track_id, e.line_no, e.before
"""


def judge_all(conn: psycopg.Connection, judge: Judge) -> Iterator[Judged]:
    """아직 판정하지 않은 말을 하나씩 판정한다. 멈추면 남은 것부터 이어 한다."""
    keep = [w for (w,) in conn.execute("SELECT word FROM lyrics_keep").fetchall()]
    for track_id, name, no, before, after in conn.execute(_WAITING).fetchall():
        row = conn.execute(
            "SELECT lyrics FROM track WHERE track_id = %s", (track_id,)
        ).fetchone()
        lines = row[0].split("\n") if row else []
        if no > len(lines):
            continue
        answer = judge(before, after, lines[no - 1])
        applied = True
        if answer == "틀림":
            old = undo(lines[no - 1], before, after)
            if old is None:
                answer = "모름"
            else:
                lines[no - 1] = space(old, keep)
                applied = False
        with conn.transaction():
            if not applied:
                conn.execute(
                    "UPDATE track SET lyrics = %s WHERE track_id = %s",
                    ("\n".join(lines), track_id),
                )
            conn.execute(
                "UPDATE lyrics_edit SET verdict = %s, applied = %s WHERE track_id = %s"
                " AND line_no = %s AND before = %s AND after = %s AND applied",
                (answer, applied, track_id, no, before, after),
            )
        yield Judged(name, before, after, answer)
