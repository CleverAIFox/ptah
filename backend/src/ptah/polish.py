"""가사의 틀린 글자를 모델이 고치고, 코드가 지나친 수정만 되돌린다.

띄어쓰기와 줄 나누기는 `layout.py`가 문법으로 정한다. 모델에게는 글자만 맡긴다.
줄 수가 다른 답은 받지 않고, 바뀐 어절마다 소리가 같은지 본다.
"""

import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .layout import lay_out, space
from .lyrics import normalize
from .sound import same_sound

POLISH_VERSION = 3  # 지시문을 바꾸면 1 올린다. 모델에게 다시 묻는다
CHECK_VERSION = (
    1  # 고침을 막는 기준(allowed, sound.py)을 바꾸면 1 올린다. 모델 없이 다시 본다
)

ATTEMPTS = 3

SPELLING_PROMPT = """너는 노래 가사의 맞춤법을 고치는 교정자다.
틀린 글자만 고치고 띄어쓰기와 나머지는 그대로 두어라.
- 줄 수와 줄 순서를 바꾸지 않는다.
- 단어를 더하거나 빼거나 다른 말로 바꾸지 않는다.
- 노래에서 들리는 소리가 달라지면 안 된다. 바램, 니가, 설레임도 그대로 둔다.
- 사투리, 줄임말, 늘여 부른 소리, 말장난은 그대로 둔다.
- 한국어와 영어가 섞여 있으면 각각의 맞춤법을 따른다. 번역하지 않는다.
- 문장부호를 새로 넣지 않는다.
고친 가사만 답한다."""

type Ask = Callable[[str, str], str]  # (지시문, 가사) -> 모델의 답


class NotPolished(Exception):
    """모델이 쓸 만한 답을 내지 못했다. 가사는 바꾸지 않는다."""


@dataclass(frozen=True)
class Edit:
    """맞춤법으로 바뀐 한 곳."""

    line_no: int
    before: str
    after: str


@dataclass
class Polished:
    """다듬은 결과."""

    text: str
    edits: list[Edit] = field(default_factory=list)
    rejected: list[Edit] = field(default_factory=list)  # 코드가 되돌린 것


_PRONOUN = tuple("나너내네니")


def _swaps_person(before: str, after: str) -> bool:
    """네가를 내가로 바꾸면 소리는 같아도 뜻이 뒤집힌다."""
    a = [w[0] for w in before.split() if w[0] in _PRONOUN]
    b = [w[0] for w in after.split() if w[0] in _PRONOUN]
    return a != b


def allowed(edit: Edit, keep: Collection[str] = ()) -> bool:
    """코드가 받아들이는 고침인가. 소리가 같고, 사람이 그대로고, 지킬 말이 없다."""
    return (
        same_sound(edit.before, edit.after)
        and not _swaps_person(edit.before, edit.after)
        and not any(k in edit.before for k in keep)
    )


def _check_line(
    no: int, old: str, new: str, keep: Collection[str], out: Polished
) -> str:
    a, b = old.split(), new.split()
    words: list[str] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, False).get_opcodes():
        if tag == "equal":
            words += a[i1:i2]
            continue
        if "".join(a[i1:i2]) == "".join(b[j1:j2]):  # 띄어쓰기만 바꾼 것
            words += a[i1:i2]
            continue
        edit = Edit(no, " ".join(a[i1:i2]), " ".join(b[j1:j2]))
        ok = allowed(edit, keep)
        (out.edits if ok else out.rejected).append(edit)
        words += b[j1:j2] if ok else a[i1:i2]
    return " ".join(words)


def spell(text: str, ask: Ask, keep: Collection[str] = ()) -> Polished:
    """맞춤법을 고친다. keep에 있는 말이 든 곳은 건드리지 않는다."""
    old = text.split("\n")
    prompt = SPELLING_PROMPT
    for _ in range(ATTEMPTS):
        new = normalize(ask(prompt, text)).split("\n")
        if len(new) == len(old) and all(
            bool(a) == bool(b) for a, b in zip(old, new, strict=True)
        ):
            break
        prompt = f"{SPELLING_PROMPT}\n\n줄 수가 달랐다. {len(old)}줄로 답하라."
    else:
        raise NotPolished("맞춤법 답의 줄 수가 계속 다릅니다")
    out = Polished("")
    out.text = "\n".join(
        _check_line(no, a, b, keep, out)
        for no, (a, b) in enumerate(zip(old, new, strict=True), 1)
    )
    return out


def polish(raw: str, ask: Ask, keep: Collection[str] = ()) -> Polished:
    """원본 가사를 규칙, 띄어쓰기와 줄, 틀린 글자 순서로 다듬는다."""
    text = normalize(raw)
    if not text:
        return Polished("")
    out = spell(lay_out(text), ask, keep)
    # 글자를 고치면 띄어쓰기를 더 잘 안다. 줄 수는 그대로 둔다
    out.text = "\n".join(space(line, keep) for line in out.text.split("\n"))
    return out


def _word(before: str) -> re.Pattern[str]:
    """띄어쓰기가 달라도 같은 말을 찾는다. 낱말 가운데는 찾지 않는다."""
    letters = re.sub(r"\s", "", before)
    return re.compile(r"(?<!\S)" + r"\s*".join(map(re.escape, letters)) + r"(?!\S)")


def rebuild(raw: str, edits: Sequence[Edit], keep: Collection[str] = ()) -> Polished:
    """모델 없이 다시 만든다. 띄어쓰기, 줄, 막는 기준만 바뀌었을 때 쓴다.

    원본을 지금 규칙으로 늘어놓고, 모델이 전에 낸 글자 고침을 지금 기준으로 다시 본다.
    고침은 원래 줄에서 먼저 찾고, 줄이 옮겨졌으면 다른 줄에서 찾는다.
    받아들이지 않거나 찾지 못한 고침은 rejected에 담는다.
    """
    text = normalize(raw)
    out = Polished("")
    if not text:
        return out
    lines = lay_out(text).split("\n")
    for e in edits:
        word = _word(e.before)
        near = e.line_no - 1
        order = [near, *(i for i in range(len(lines)) if i != near)]
        found = next(
            (i for i in order if 0 <= i < len(lines) and word.search(lines[i])), None
        )
        if found is None or not allowed(e, keep):
            out.rejected.append(e)
            continue
        lines[found] = word.sub(lambda _, a=e.after: a, lines[found], count=1)
        out.edits.append(Edit(found + 1, e.before, e.after))
    out.text = "\n".join(space(line, keep) for line in lines)
    return out
