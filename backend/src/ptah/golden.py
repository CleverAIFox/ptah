"""골든셋. 사람이 맞다, 틀리다를 정한 낱말 짝이다.

저장소가 공개라 가사 줄은 적지 않고 짝만 적는다. 학습에 쓰지 않고, 규칙이나 모델을
바꿀 때마다 같은 짝으로 다시 재는 데만 쓴다.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .judge import Judge
from .layout import space

PATH = Path(__file__).parents[2] / "golden" / "words.tsv"


@dataclass(frozen=True)
class Pair:
    """사람이 정한 짝 하나."""

    before: str
    after: str
    right: bool

    @property
    def spacing_only(self) -> bool:
        """글자는 같고 띄어쓰기만 다르다. 코드가 정한 것이다."""
        return "".join(self.before.split()) == "".join(self.after.split())


def read(path: Path = PATH) -> list[Pair]:
    """파일의 짝. 없으면 빈 목록."""
    if not path.is_file():
        return []
    rows = (ln.split("\t") for ln in path.read_text("utf-8").splitlines() if ln)
    return [Pair(before, after, label == "맞음") for before, after, label in rows]


def write(pairs: Iterable[Pair], path: Path = PATH) -> None:
    """짝마다 하나만, 늘 같은 순서로 적는다. 같은 짝은 나중 답을 쓴다."""
    last = {(p.before, p.after): p for p in pairs}
    path.parent.mkdir(exist_ok=True)
    text = "".join(
        f"{p.before}\t{p.after}\t{'맞음' if p.right else '틀림'}\n"
        for _, p in sorted(last.items())
    )
    path.write_text(text, encoding="utf-8")


def spacing_misses(pairs: Iterable[Pair]) -> list[Pair]:
    """띄어쓰기 규칙이 사람의 답과 어긋나는 짝."""
    return [
        p
        for p in pairs
        if p.spacing_only and (space(p.before) == p.after) is not p.right
    ]


def score(pairs: Iterable[Pair], judge: Judge) -> Counter[tuple[bool, str]]:
    """판정자를 잰다. (사람의 답, 판정)마다 몇 개인지."""
    return Counter(
        (p.right, judge(p.before, p.after, p.after))
        for p in pairs
        if not p.spacing_only
    )
