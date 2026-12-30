"""넣은 파일을 네 갈래로 나누고, 표기와 앨범아트를 보관함에 맞춘다(ADR-0015).

짝짓기(`ingest`)가 끝난 계획을 보관함의 모습(`Shelf`)과
사람이 고른 답(`Answers`)으로 나눈다.

| 넣은 mp3 | 갈래 |
| --- | --- |
| 노래 목록에 있고 보관함에 없다 | 새 곡(`new`). 일곱 단계 전부 |
| 노래 목록에 없고 파일 이름이 보관함의 한 곡과 맞는다 | mp3만 바꾸기(`replace`) |
| 보관함에 있고 소리도 같다 | 이미 있어요(`same`). 이번 일에서 뺀다 |
| 어디에도 맞지 않는다 | 지금처럼 시작을 막는다 |

- 목록에 있는데 보관함에도 있고 소리가 다르면
  그 줄에서 `mp3만 바꾸기`와 `빼기`를 고른다.
- 같은 소리인지는 48kHz로 맞춘 뒤의 소리 지문으로 본다(`edits._new_mp3`와 같다).
- 표기: 가수(한 명씩)와 앨범명이 대소문자나 띄어쓰기만 다르면 보관함의 표기를 따른다.
  보관함에 없으면 이 목록에서 먼저 적힌 줄을 따른다. 곡명은 바꾸지 않는다.
  짝짓기는 바꾸기 전 표기로 했고, 이미 있는 곡인지는 바꾼 뒤 표기로 본다.
- 가수 묻는 차례: 별칭 표 → 보관함과 같은 표기 → 괄호 밖·안이 보관함과 맞으면 묻기 →
  MusicBrainz 후보가 있으면 묻기 → 처음 보는 가수(골라도 되고 안 골라도 된다).
  스스로 합치지 않는다.
- 앨범아트: 앨범명이 같고 가수가 한 명이라도 겹치면 보관함의 그림을 쓴다. 겹치지 않으면
  앨범마다 한 번 묻는다(넣은 그림이 보관함의 것과 같으면 묻지 않는다). 둘 이상이면
  먼저 들어온 곡의 것을 쓴다.
- 길이: 48kHz로 맞춘 뒤의 길이가 적은 길이와 1초 이상 다르면 시작 전에 알린다.

파일은 읽기만 한다. 곡 번호 같은 내부 값은 화면 글에 넣지 않는다.
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .artists import alias_key, join, people, sides, spelling
from .ingest import (
    ART_MISSING,
    LENGTH_LIMIT_SEC,
    MP3_MISSING,
    Entry,
    Picked,
    Plan,
    Planned,
    key,
)
from .library import Alias

LIMIT = 100  # 새 곡. mp3 바꾸기는 세지 않는다(batch.LIMIT와 같다)
CHECK_GAP = 0.8  # 48kHz가 아니고 적은 길이와 이보다 많이 다른 곡만 맞춰 본다
SAME = "이미 있어요"
LIBRARY_ART = "보관함 그림을 써요"
NEW_ARTIST = "처음 보는 가수"
_COPY = re.compile(r"\s\(\d+\)$")  # 다운로드가 같은 이름에 붙인 번호


@dataclass(frozen=True)
class Known:
    """보관함의 곡 하나(지우지 않은 것)."""

    track_id: int
    title: str
    artist: str
    album: str
    album_id: int
    art_sha256: str
    sound: str
    duration_ms: int


@dataclass
class Shelf:
    """노래 추가 표를 열 때 한 번에 읽은 보관함의 모습. 들어온 차례(번호)로 둔다."""

    songs: list[Known]
    aliases: dict[str, Alias]

    def __post_init__(self) -> None:
        self.songs = sorted(self.songs, key=lambda k: k.track_id)
        self.by_name: dict[tuple[str, str], Known] = {
            (k.artist.lower(), k.title.lower()): k for k in self.songs
        }
        self.by_file: dict[str, list[Known]] = {}
        self.person_spelling: dict[str, str] = {}  # 표기 열쇠 → 먼저 들어온 표기
        self.person_key: dict[str, list[str]] = {}  # 별칭 열쇠 → 보관함의 표기들
        self.album_spelling: dict[str, str] = {}
        self.albums: dict[str, list[Known]] = {}  # ingest.key(앨범명) → 곡들
        for k in self.songs:
            self.by_file.setdefault(key(f"{k.artist}-{k.title}"), []).append(k)
            for p in people(k.artist):
                self.person_spelling.setdefault(spelling(p), p)
                names = self.person_key.setdefault(alias_key(p), [])
                if p not in names:
                    names.append(p)
            self.album_spelling.setdefault(spelling(k.album), k.album)
            self.albums.setdefault(key(k.album), []).append(k)

    @classmethod
    def read(cls, rows: Iterable[dict[str, Any]], aliases: dict[str, Alias]) -> Shelf:
        """`Library.songs()`의 줄과 별칭 표로."""
        return cls(
            [
                Known(
                    int(r["track_id"]),
                    str(r["title"]),
                    str(r["artist"]),
                    str(r["album"]),
                    int(r["album_id"]),
                    str(r["art_sha256"]),
                    str(r["sound_sha256"]),
                    int(r["duration_ms"]),
                )
                for r in rows
            ],
            aliases,
        )

    def persons(self) -> list[str]:
        """보관함의 가수(한 명씩), 들어온 차례."""
        return list(self.person_spelling.values())


@dataclass(frozen=True)
class Heard:
    """48kHz로 맞춘 뒤의 길이와 소리 지문."""

    seconds: float
    sound: str
    converted: bool


type Probe = Callable[[Path], Heard]


class Unchecked:
    """MusicBrainz에 묻지 못했다(503이 이어짐, 인터넷 없음). 「후보 없음」과 다르다."""


UNCHECKED = Unchecked()
# 처음 보는 이름 → 같은 가수의 다른 이름들(아직 모르면 None, 묻지 못했으면 UNCHECKED)
type Hints = Callable[[str], list[str] | Unchecked | None]


def no_hints(_name: str) -> list[str] | None:
    """MusicBrainz를 쓰지 않는다."""
    return []


class NoLookup:
    """가수 후보를 밖에서 찾지 않는다. 처음 보는 가수는 사람이 직접 고른다."""

    ticks = 0  # 찾은 결과가 늘 때마다 는다(화면이 다시 읽게)

    def get(self, name: str) -> list[str] | None:
        """후보 없음."""
        return no_hints(name)

    def progress(self, _waiting: int) -> dict[str, int] | None:
        """확인 중인 것이 없다."""
        return None

    def again(self) -> int:
        """다시 물을 것이 없다."""
        return 0


@dataclass
class Answers:
    """사람이 고른 답. 노래 추가를 비우면 같이 비운다."""

    picks: dict[str, str] = field(default_factory=dict)  # 물음 id → 답
    kept: set[str] = field(default_factory=set)  # 그대로 두기를 누른 표기 바꾸기 id


@dataclass
class Question:
    """사람이 정할 것 하나. blocking이면 답하기 전에 시작이 눌리지 않는다."""

    id: str
    kind: str  # exists, match, album, artist, unseen
    text: str
    options: list[tuple[str, str]]  # (값, 글)
    answer: str | None
    blocking: bool = True

    @property
    def open(self) -> bool:
        """아직 답하지 않았다."""
        return self.blocking and self.answer is None

    def view(self) -> dict[str, object]:
        """화면에 줄 모양."""
        return {
            "id": self.id,
            "kind": self.kind,
            "text": self.text,
            "options": [{"value": v, "label": t} for v, t in self.options],
            "answer": self.answer,
            "blocking": self.blocking,
        }


@dataclass(frozen=True)
class Rename:
    """표기 바꾸기 하나. 그대로 두기를 누르면 kept다."""

    id: str
    field: str  # artist, album
    before: str
    after: str
    kept: bool

    def view(self) -> dict[str, object]:
        """화면에 줄 모양."""
        return {
            "id": self.id,
            "field": self.field,
            "before": self.before,
            "after": self.after,
            "kept": self.kept,
        }


@dataclass
class Row:
    """추가 표의 한 줄."""

    key: str
    kind: str  # new, replace, same, skip, decide
    planned: Planned | None  # 노래 목록의 줄이면
    entry: Entry | None  # 바꾼 뒤 표기(새 곡) 또는 보관함의 곡(바꾸기)
    mp3: Picked | None = None
    target: Known | None = None  # mp3를 바꿀 보관함의 곡
    renames: list[Rename] = field(default_factory=list)
    questions: list[Question] = field(default_factory=list)
    art_album: int | None = None
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def open(self) -> int:
        """정할 것 수."""
        return sum(q.open for q in self.questions)

    def view(self) -> dict[str, object]:
        """화면에 줄 모양(api.ts의 Planned). 곡 번호는 넣지 않는다."""
        if self.planned is not None:
            out = self.planned.view()
        else:
            out = {
                "key": self.key,
                "title": "",
                "artist": "",
                "album": "",
                "length": "",
                "source": "애플",
                "mp3": self.mp3.name if self.mp3 else None,
                "lyrics": None,
                "art": None,
                "mp3Seconds": None,
                "quality": None,
                "rate": None,
                "exists": True,
            }
        if self.entry is not None:
            e = self.entry
            out |= {"title": e.title, "artist": e.artist, "album": e.album}
            out["length"] = e.length
        out |= {
            "kind": self.kind,
            "renames": [r.view() for r in self.renames],
            "questions": [q.view() for q in self.questions],
            "libraryArt": self.art_album is not None,
            "notes": self.notes,
            "problems": self.problems,
            "open": self.open,
        }
        return out


@dataclass(frozen=True)
class Swap:
    """mp3 바꾸기 하나: 보관함의 곡과 고른 mp3."""

    track_id: int
    path: Path
    label: str  # 「가수 - 곡명」. 기록과 화면 글에만


@dataclass
class Sorted:
    """나눈 결과."""

    rows: list[Row]
    new: list[Planned]  # 묶음(batch)에 넘길 새 곡. 표기는 바꾼 뒤, 그림은 정한 대로
    swaps: list[Swap]
    aliases: list[Alias]  # 새 곡과 같은 트랜잭션에 적을 가수 답
    files: list[Picked]  # 묶음에 넘길 파일(새 곡의 것과 노래 목록)
    left: list[Picked]  # 이번 일에서 뺀 파일(지우지 않는다)
    unused: set[str]  # 아직 어느 곡의 것도 아닌 파일
    waiting: int = 0  # MusicBrainz 답을 아직 모르는 이름 수
    unchecked: int = 0  # MusicBrainz에 묻지 못한 이름 수(「확인하지 못한 가수 N명」)

    @property
    def open(self) -> int:
        """정할 것 수."""
        return sum(r.open for r in self.rows)

    def counts(self) -> dict[str, int]:
        """갈래마다 수."""
        out = {"new": 0, "replace": 0, "same": 0, "skip": 0, "decide": 0}
        for r in self.rows:
            out[r.kind] += 1
        return out

    @property
    def ready(self) -> bool:
        """시작해도 된다: 할 일이 있고, 안 맞는 줄과 정할 것과 짝 없는 파일이 없다."""
        return (
            bool(self.new or self.swaps)
            and len(self.new) <= LIMIT
            and not self.open
            and not any(r.problems for r in self.rows)
            and not self.unused
        )


# ── 길이
def cut_for(gap: float) -> float:
    """적은 길이보다 gap초 긴 곡의 뒤를 몇 초 자르면 1초 안으로 들어오나.

    0.1초 단위로 넉넉히 올린다.
    """
    return max(0.1, math.ceil((gap - LENGTH_LIMIT_SEC) * 10 + 1e-6) / 10)


def length_problem(heard: Heard, written_ms: int) -> str | None:
    """맞춘 뒤 길이가 적은 길이와 1초 이상 다르면 알릴 글."""
    gap = heard.seconds - written_ms / 1000
    if abs(gap) < LENGTH_LIMIT_SEC:
        return None
    if not heard.converted:
        return f"적은 길이와 mp3 길이가 {abs(gap):.1f}초 달라요"
    if gap > 0:
        return (
            f"48kHz로 맞추면 {gap:.2f}초 길어요. 뒤를 {cut_for(gap):.1f}초 잘라 주세요"
        )
    return f"48kHz로 맞추면 {-gap:.2f}초 짧아요. 적은 길이를 확인해 주세요"


def _sha(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


# ── 나누기
class _Names:
    """이번 목록의 표기 바꾸기와 가수 물음. 같은 이름은 한 번만 묻는다."""

    def __init__(self, shelf: Shelf, answers: Answers, hints: Hints) -> None:
        self.shelf = shelf
        self.answers = answers
        self.hints = hints
        self.first_person: dict[str, str] = {}  # 이 목록에서 먼저 적힌 표기
        self.first_album: dict[str, str] = {}
        self.aliases: dict[str, Alias] = {}
        self.unknown: set[str] = set()  # MusicBrainz 답을 아직 모르는 이름
        self.unchecked: set[str] = set()  # MusicBrainz에 묻지 못한 이름

    def remember(self, entries: Iterable[Entry]) -> None:
        """목록의 차례로 먼저 적힌 표기를 적는다."""
        for e in entries:
            for p in people(e.artist):
                self.first_person.setdefault(spelling(p), p)
            self.first_album.setdefault(spelling(e.album), e.album)

    def _kept(self, rid: str) -> bool:
        return rid in self.answers.kept

    def person(self, p: str, row: Row) -> str:
        """한 명의 쓸 표기. 바꾸면 row에 적고, 물을 것이 있으면 row에 단다."""
        rid = f"artist:{p}"
        kept = self._kept(rid)

        def renamed(after: str) -> str:
            if after == p:
                return p
            row.renames.append(Rename(rid, "artist", p, after, kept))
            return p if kept else after

        found = self.shelf.aliases.get(alias_key(p))
        if found is not None:  # 1. 별칭 표: 묻지 않는다
            return renamed(found.artist)
        same = self.shelf.person_spelling.get(spelling(p))
        if same is not None:  # 2. 보관함과 같은 이름(표기만 다름)
            return renamed(same)
        qid = f"artist:{alias_key(p)}"
        answer = self.answers.picks.get(qid)
        candidates = self._candidates(p)
        if candidates:  # 3·4. 괄호 밖·안이나 MusicBrainz가 보관함의 가수와 맞는다
            q = Question(
                qid,
                "artist",
                f"{p}: 보관함의 {', '.join(candidates)}와 같은 가수인가요?",
                [(c, f"같은 가수예요({c})") for c in candidates]
                + [("", "다른 가수예요")],
                answer if answer == "" or answer in candidates else None,
            )
            row.questions.append(q)
            if q.answer is None:
                return p
            chosen = (
                q.answer or p
            )  # 다른 가수: 들어온 이름 그대로(다시 묻지 않게 적는다)
            self.aliases[alias_key(p)] = Alias(alias_key(p), p, chosen)
            return renamed(chosen)
        earlier = self.first_person.get(spelling(p), p)
        if earlier != p:  # 보관함에 없으면 이 목록에서 먼저 적힌 줄을 따른다
            return renamed(earlier)
        persons = self.shelf.persons()
        row.questions.append(
            Question(
                qid,
                "unseen",
                f"{NEW_ARTIST}: {p}",
                [(c, c) for c in persons],
                answer if answer in persons else None,
                blocking=False,
            )
        )
        if answer in persons:  # 같은 가수예요
            self.aliases[alias_key(p)] = Alias(alias_key(p), p, answer)
            return renamed(answer)
        return p  # 고르지 않으면 새 가수로 넣고, 별칭 표에 적지 않는다

    def _candidates(self, p: str) -> list[str]:
        out: list[str] = []
        for side in sides(p):
            for c in self.shelf.person_key.get(alias_key(side), []):
                if c not in out:
                    out.append(c)
        hinted = self.hints(p)
        if hinted is None:
            self.unknown.add(p)
        if isinstance(hinted, Unchecked):
            self.unchecked.add(p)
            hinted = None
        for other in hinted or []:  # 같은 가수의 다른 이름 → 보관함의 그 가수
            for c in self.shelf.person_key.get(alias_key(other), []):
                if c not in out:
                    out.append(c)
        return out

    def album(self, album: str, row: Row) -> str:
        """앨범명의 쓸 표기."""
        rid = f"album:{album}"
        kept = self._kept(rid)
        after = self.shelf.album_spelling.get(spelling(album)) or self.first_album.get(
            spelling(album), album
        )
        if after == album:
            return album
        row.renames.append(Rename(rid, "album", album, after, kept))
        return album if kept else after


def _art(
    s: Planned, e: Entry, shelf: Shelf, answers: Answers, row: Row, asked: set[str]
) -> int | None:
    """보관함의 그림을 쓸 앨범. 새 그림을 쓰면 None. 물을 것이 있으면 row에 단다."""
    same_name = shelf.albums.get(key(e.album), [])
    if not same_name:
        return None
    mine = {alias_key(p) for p in people(e.artist)}
    overlap = [k for k in same_name if mine & {alias_key(p) for p in people(k.artist)}]
    if overlap:  # 가수가 겹친다: 먼저 들어온 곡의 그림
        return overlap[0].album_id
    given = _sha(s.art.path if s.art else None)
    for k in same_name:
        if given is not None and k.art_sha256 == given:
            return k.album_id  # 넣은 그림이 보관함의 것과 같다: 묻지 않는다
    qid = f"album:{spelling(e.album)}"
    answer = answers.picks.get(qid)
    q = Question(
        qid,
        "album",
        f"{e.album}: 보관함의 같은 이름 앨범과 같은 앨범인가요?",
        [("same", "같은 앨범이에요"), ("different", "다른 앨범이에요")],
        answer if answer in ("same", "different") else None,
        blocking=qid not in asked,  # 앨범마다 한 번만 묻는다
    )
    asked.add(qid)
    row.questions.append(q)
    if q.answer == "same":
        return same_name[0].album_id
    return None


def _exists_question(row: Row, answers: Answers) -> str | None:
    qid = f"exists:{row.key}"
    answer = answers.picks.get(qid)
    q = Question(
        qid,
        "exists",
        "보관함에 이미 있는 곡이에요. 소리가 달라요",
        [("replace", "mp3만 바꾸기"), ("skip", "빼기")],
        answer if answer in ("replace", "skip") else None,
    )
    row.questions.append(q)
    return q.answer


def sort(
    plan: Plan,
    shelf: Shelf,
    answers: Answers,
    probe: Probe,
    hints: Hints = no_hints,
) -> Sorted:
    """계획을 네 갈래로 나누고 표기와 그림을 맞춘다. 파일은 읽기만 한다."""
    names = _Names(shelf, answers, hints)
    names.remember(s.entry for s in plan.songs if s.entry)
    rows: list[Row] = []
    new: list[Planned] = []
    swaps: list[Swap] = []
    asked_albums: set[str] = set()
    by_id = {p.id: p for p in plan.files}
    taken: set[str] = set()  # 갈래가 정해진 mp3

    for s in plan.songs:
        e = s.entry
        row = Row(s.key, "new", s, e, s.mp3)
        rows.append(row)
        if e is None:
            row.problems = list(s.problems)
            continue
        artist = join([names.person(p, row) for p in people(e.artist)])
        album = names.album(e.album, row)
        converted = replace(e, artist=artist, album=album)
        row.entry = converted
        known = shelf.by_name.get((artist.lower(), e.title.lower()))
        problems = list(s.problems)
        if known is not None:
            row.target = known
            row.renames = []  # 이미 있는 곡은 표기를 바꾸지 않는다
            row.questions = []
            mp3_problems = [p for p in problems if p.startswith(("mp3", MP3_MISSING))]
            if s.mp3 is None or s.mp3.path is None or mp3_problems:
                row.problems = mp3_problems or [MP3_MISSING]
                continue
            taken.add(s.mp3.id)
            try:
                heard = probe(s.mp3.path)
            except Exception:  # noqa: BLE001 - 읽지 못하는 mp3
                row.problems = ["mp3를 읽지 못했어요"]
                continue
            if heard.sound == known.sound:
                row.kind = "same"
                row.notes.append(SAME)
                continue
            choice = _exists_question(row, answers)
            if choice is None:
                row.kind = "decide"
            elif choice == "skip":
                row.kind = "skip"
            else:
                row.kind = "replace"
                if why := length_problem(heard, known.duration_ms):
                    row.problems = [why]
                else:
                    swaps.append(Swap(known.track_id, s.mp3.path, _label(known)))
            continue
        art_album = _art(s, converted, shelf, answers, row, asked_albums)
        if art_album is not None:
            row.art_album = art_album
            row.notes.append(LIBRARY_ART)
            problems = [p for p in problems if p != ART_MISSING]
        elif any(q.kind == "album" and q.answer is None for q in row.questions):
            problems = [p for p in problems if p != ART_MISSING]  # 답한 뒤에 본다
        if s.rate and s.mp3 and s.mp3.path and s.mp3_seconds is not None:
            gap = abs(s.mp3_seconds - e.duration_ms / 1000)
            if gap > CHECK_GAP:  # 어림하지 않고 실제로 맞춰 본다
                try:
                    why = length_problem(probe(s.mp3.path), e.duration_ms)
                except Exception:  # noqa: BLE001 - 맞추지 못하는 mp3
                    why = "48kHz로 맞추지 못했어요"
                if why:
                    problems.append(why)
        row.problems = problems
        if not problems:
            new.append(replace(s, entry=converted, art_album=art_album))

    # 노래 목록에 없는 mp3: 파일 이름이 보관함의 곡과 맞으면 바꾸기나 이미 있어요
    for fid in sorted(plan.unused):
        f = by_id[fid]
        if f.kind != "mp3" or f.path is None or fid in taken:
            continue
        found = shelf.by_file.get(key(f.stem)) or shelf.by_file.get(
            key(_COPY.sub("", f.stem)), []
        )
        if not found:
            continue
        taken.add(fid)
        row = Row(f"mp3:{fid}", "replace", None, None, f)
        rows.append(row)
        target = found[0]
        if len(found) > 1:
            qid = f"match:{fid}"
            answer = answers.picks.get(qid)
            choices = {str(k.track_id): k for k in found}
            q = Question(
                qid,
                "match",
                f"{f.name}: 어느 곡의 mp3인가요?",
                [(str(i), _label(k)) for i, k in choices.items()] + [("skip", "빼기")],
                answer if answer in choices or answer == "skip" else None,
            )
            row.questions.append(q)
            if q.answer is None:
                row.kind = "decide"
                row.entry = Entry(f.stem, "", "", target.duration_ms, "애플")
                continue
            if q.answer == "skip":
                row.kind = "skip"
                continue
            target = choices[q.answer]
        row.target = target
        row.entry = Entry(
            target.title, target.artist, target.album, target.duration_ms, "애플"
        )
        try:
            heard = probe(f.path)
        except Exception:  # noqa: BLE001 - 읽지 못하는 mp3
            row.problems = ["mp3를 읽지 못했어요"]
            continue
        if heard.sound == target.sound:
            row.kind = "same"
            row.notes.append(SAME)
            continue
        if why := length_problem(heard, target.duration_ms):
            row.problems = [why]
            continue
        swaps.append(Swap(target.track_id, f.path, _label(target)))

    # 묶음에 넘길 파일: 새 곡의 것과, 모든 줄이 새 곡일 때의 노래 목록
    used = {p.id for s in new for p in (s.mp3, s.art, s.lyrics) if p}
    listed_all_new = all(r.kind == "new" for r in rows if r.planned is not None)
    files = [
        p
        for p in plan.files
        if p.id in used or (p.kind == "list" and listed_all_new and new)
    ]
    swap_paths = {str(w.path) for w in swaps}
    unused = {fid for fid in plan.unused if fid not in taken}
    left = [
        p
        for p in plan.files
        if p.path
        and p not in files
        and str(p.path) not in swap_paths
        and p.id not in unused
    ]
    # 사람이 정할 것이 있는 줄을 맨 위에, 그다음 안 맞는 줄
    rows.sort(key=lambda r: (not r.open, not r.problems))
    return Sorted(
        rows,
        new,
        swaps,
        list(names.aliases.values()) if new else [],
        files,
        left,
        unused,
        len(names.unknown),
        len(names.unchecked),
    )


def _label(k: Known) -> str:
    return f"{k.artist} - {k.title}"


def batch_plan(plan: Plan, done: Sorted) -> Plan:
    """묶음(batch)에 넘길 계획: 새 곡과 그 파일만."""
    return Plan(done.new, done.files, set(), plan.refused)


# ── 소리 듣기(캐시)
class Ears:
    """mp3를 48kHz로 맞춘 뒤의 길이와 소리 지문. 같은 파일은 한 번만 맞춘다."""

    def __init__(self, folder: Callable[[], Path]) -> None:
        self._folder = folder
        self._lock = threading.Lock()
        self._heard: dict[tuple[str, int, int], Heard] = {}

    def __call__(self, path: Path) -> Heard:
        """맞춰 보고 결과를 기억한다. 원본은 읽기만 한다."""
        from . import mp3, resample
        from .ingest import mp3_seconds

        st = path.stat()
        k = (str(path), st.st_size, st.st_mtime_ns)
        with self._lock:
            if k in self._heard:
                return self._heard[k]
            if not resample.needs(path):
                heard = Heard(mp3_seconds(path), mp3.sound(path), False)
            else:
                folder = self._folder()
                made = resample.prepared(path, folder)
                try:
                    heard = Heard(mp3_seconds(made), mp3.sound(made), True)
                finally:
                    if made != path:
                        made.unlink(missing_ok=True)
            self._heard[k] = heard
            return heard


def counted(rows: Sequence[Row]) -> str:
    """`새 곡 100 · mp3 바꾸기 2`."""
    n = {"new": 0, "replace": 0, "same": 0}
    for r in rows:
        if r.kind in n:
            n[r.kind] += 1
    parts = [f"새 곡 {n['new']}", f"mp3 바꾸기 {n['replace']}"]
    if n["same"]:
        parts.append(f"{SAME} {n['same']}")
    return " · ".join(parts)
