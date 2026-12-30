"""고른 파일과 붙여 넣은 글을 모아 곡마다 짝짓는다. 폴더 이름에 기대지 않는다.

- 파일은 내용으로 가린다: mp3, 앨범아트(JPEG, PNG), 글(txt).
  글은 줄 모양으로 노래 목록과 가사를 가른다.
  다른 확장자는 이름과 까닭을 보이고 받지 않는다.
- 짝은 파일 이름으로 짓는다. 순서로 짓지 않는다. mp3는 `<가수>-<곡명>`,
  가사는 `<곡명>`이나 `<곡명>(<가수>)`, 앨범아트는 `<앨범>`. 여러 곡의 가사를
  한 글에 쓸 때는 곡마다 첫 줄에 `[곡명/가수]`를 쓴다.
- 짝이 없는 파일은 사람이 곡을 고른다(`assign`).
  짝이 하나로 정해지지 않으면 고르지 않고 까닭을 남긴다.
- 안 맞는 곡이 하나라도 있으면 아무것도 넣지 않는다(`Plan.ready`).

파일은 읽기만 한다. 옮기거나 지우거나 고치지 않는다.
"""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path

from mutagen import MutagenError
from mutagen.mp3 import MP3

from .lyrics import decode

LENGTH_LIMIT_SEC = 1  # 이보다 작아야 한다. 딱 1초 차이도 받지 않는다
_FORBIDDEN = re.compile(r'[\\/:*?"<>|\s]')
_LINE = re.compile(
    r"^(?P<head>.+?)///(?P<min>\d{1,2}):(?P<sec>[0-5]\d)(?:////(?P<source>애플|벅스))?$"
)
_LIST_SHAPE = re.compile(r"///\d{1,2}:[0-5]\d(?:////\S+)?\s*$")
_HEADER = re.compile(r"^\[(?P<title>[^\]/]+)/(?P<artist>[^\]]+)\]\s*$")
ARTS = {".jpg", ".jpeg", ".jfif", ".png"}
KINDS = "mp3, txt, jpg, png만 받아요"
NO_READ = (
    "읽을 수 없어요. 맥 설정의 개인정보 보호 및 보안에서"
    " Ptah가 이 파일이 있는 곳을 읽게 해 주세요"
)


MISSING = "파일을 찾지 못했어요. 그 자리에 있는지 보고 다시 골라 주세요"
ART_MISSING = "앨범아트가 없어요. 파일 이름은 `앨범.jpg`예요"
MP3_MISSING = "mp3가 없어요. 파일 이름은 `가수-곡명.mp3`예요"


class Problem(Exception):
    """이 곡을 넣지 못하는 까닭."""


def key(name: str) -> str:
    """공백, 금지 문자, 대소문자, 자모 분리 차이를 없앤 비교용 이름."""
    return _FORBIDDEN.sub("", unicodedata.normalize("NFC", name)).casefold()


@dataclass(frozen=True)
class Entry:
    """노래 목록의 한 줄(또는 한 곡 넣기의 네 칸)."""

    title: str
    artist: str
    album: str
    duration_ms: int
    source: str

    @property
    def length(self) -> str:
        """`4:23`."""
        s = self.duration_ms // 1000
        return f"{s // 60}:{s % 60:02}"


def parse_line(line: str, mp3_keys: set[str] = frozenset()) -> Entry:  # type: ignore[assignment]
    """`곡명/가수//앨범///4:23` 한 줄을 읽는다. 출처가 없으면 애플이다."""
    m = _LINE.match(unicodedata.normalize("NFC", line).strip())
    if not m:
        raise Problem("`곡명/가수//앨범///분:초` 모양이 아니에요")
    parts = m["head"].split("//")
    if len(parts) != 2:
        raise Problem("`//`는 앨범명 앞에 한 번만 있어야 해요")
    names, album = parts[0].strip(), parts[1].strip()
    cuts = [i for i, ch in enumerate(names) if ch == "/"]
    pairs = [(names[:i].strip(), names[i + 1 :].strip()) for i in cuts]
    if len(pairs) > 1:  # 가수 이름에 /가 있으면 mp3 파일 이름으로 가린다
        pairs = [(t, a) for t, a in pairs if key(f"{a}-{t}") in mp3_keys]
        if len(pairs) != 1:
            raise Problem("이름에 `/`가 있어요. mp3 파일 이름을 확인해 주세요")
    if not pairs or not all((*pairs[0], album)):
        raise Problem("곡명, 가수, 앨범 중 빈칸이 있어요")
    title, artist = pairs[0]
    ms = (int(m["min"]) * 60 + int(m["sec"])) * 1000
    return Entry(title, artist, album, ms, m["source"] or "애플")


def parse_length(text: str) -> int:
    """`4:23`을 밀리초로."""
    m = re.fullmatch(r"\s*(\d{1,2}):([0-5]\d)\s*", text)
    if not m:
        raise Problem("길이는 `분:초` 모양으로 적어 주세요(예: 4:23)")
    return (int(m[1]) * 60 + int(m[2])) * 1000


def is_list(text: str) -> bool:
    """줄 모양으로 노래 목록인지 본다.

    빈 줄을 뺀 줄의 절반 넘게 `///분:초`로 끝나면 목록이다.
    """
    lines = [ln for ln in text.splitlines() if ln.strip()]
    hits = sum(bool(_LIST_SHAPE.search(ln)) for ln in lines)
    return bool(lines) and hits * 2 > len(lines)


def split_lyrics(text: str) -> list[tuple[tuple[str, str] | None, str]]:
    """가사 글을 곡마다 나눈다. `[곡명/가수]` 줄이 없으면 한 곡이다.

    Returns:
        (곡명, 가수) 또는 None과 그 곡의 가사.
    """
    lines = text.splitlines()
    heads = [i for i, ln in enumerate(lines) if _HEADER.match(ln.strip())]
    if not heads:
        return [(None, text)]
    out: list[tuple[tuple[str, str] | None, str]] = []
    if "\n".join(lines[: heads[0]]).strip():
        out.append((None, "\n".join(lines[: heads[0]])))
    for i, at in enumerate(heads):
        m = _HEADER.match(lines[at].strip())
        assert m is not None
        end = heads[i + 1] if i + 1 < len(heads) else len(lines)
        body = "\n".join(lines[at + 1 : end]).strip("\n")
        out.append(((m["title"].strip(), m["artist"].strip()), body))
    return out


def _rate(path: Path) -> str | None:
    from . import resample

    try:
        return resample.NOTE if resample.needs(path) else None
    except Exception:  # noqa: BLE001 - 읽지 못하면 알림만 없다(길이 검사가 막는다)
        return None


def _quality(path: Path) -> str | None:
    from . import mp3

    try:
        return mp3.quality(path)
    except Exception:  # noqa: BLE001 - 읽지 못하면 알림만 없다(길이 검사가 막는다)
        return None


def mp3_seconds(path: Path) -> float:
    """mp3의 실제 길이(초).

    Raises:
        Problem: 읽을 수 없거나 mp3가 아니다.
    """
    try:
        return MP3(path).info.length
    except PermissionError:
        raise Problem(NO_READ) from None
    except MutagenError as e:  # mutagen은 읽기 오류를 감싸서 던진다
        if isinstance(e.__cause__, PermissionError):
            raise Problem(NO_READ) from None
        raise Problem("mp3로 읽을 수 없는 파일이에요") from None
    except OSError:
        raise Problem("mp3로 읽을 수 없는 파일이에요") from None


def unreadable(path: Path) -> str | None:
    """고른 뒤에 읽을 수 없게 된 파일의 까닭. 읽을 수 있으면 None."""
    try:
        with path.open("rb"):
            return None
    except PermissionError:
        return NO_READ
    except OSError:
        return MISSING


@dataclass
class Picked:
    """받은 파일 하나나 붙여 넣은 글 한 덩이."""

    id: str
    name: str
    kind: str  # list, lyrics, mp3, art
    path: Path | None = None
    text: str = ""
    # 가사 덩이의 머리 [곡명/가수]. 없으면 파일 이름으로 짝짓는다
    head: tuple[str, str] | None = None

    @property
    def stem(self) -> str:
        """짝짓기에 쓰는 이름. 확장자를 뺀다."""
        return Path(self.name).stem if self.path else self.name


@dataclass
class Planned:
    """넣을 곡 하나."""

    key: str
    entry: Entry | None
    line: str  # 목록에 적힌 그대로. 줄 모양이 틀린 곡은 이것만 있다
    mp3: Picked | None = None
    lyrics: Picked | None = None
    art: Picked | None = None
    mp3_seconds: float | None = None
    quality: str | None = None  # 320kbps가 아니면 실제 값(막지 않는다)
    rate: str | None = None  # 48kHz가 아니면 "48kHz로 맞춰요"
    exists: bool = False
    problems: list[str] = field(default_factory=list)
    art_album: int | None = None  # 보관함의 그림을 쓸 앨범(ADR-0015). 보이지 않는다

    def view(self) -> dict[str, object]:
        """화면에 줄 모양(api.ts의 Planned)."""
        e = self.entry
        return {
            "key": self.key,
            "title": e.title if e else self.line,
            "artist": e.artist if e else "",
            "album": e.album if e else "",
            "length": e.length if e else "",
            "source": e.source if e else "애플",
            "mp3": self.mp3.name if self.mp3 else None,
            "lyrics": self.lyrics.name if self.lyrics else None,
            "art": self.art.name if self.art else None,
            "mp3Seconds": round(self.mp3_seconds, 1) if self.mp3_seconds else None,
            "quality": self.quality,
            "rate": self.rate,
            "exists": self.exists,
            "problems": self.problems,
        }


@dataclass
class Plan:
    """짝짓기 결과. problems가 있는 곡이 먼저 온다."""

    songs: list[Planned]
    files: list[Picked]
    unused: set[str]
    refused: list[tuple[str, str]]

    @property
    def ready(self) -> bool:
        """넣어도 된다: 곡이 하나 이상이고 안 맞는 곡이 없다."""
        return bool(self.songs) and not any(s.problems for s in self.songs)

    def bad(self) -> list[Planned]:
        """안 맞는 곡."""
        return [s for s in self.songs if s.problems]


class Basket:
    """노래 추가에 모은 것. 화면 서버가 하나를 들고, 명령줄은 한 번 쓰고 버린다."""

    def __init__(self) -> None:
        self.files: list[Picked] = []
        self.refused: list[tuple[str, str]] = []
        self.hints: dict[str, str] = {}  # 파일 이름 → 떨어진 칸(list, lyrics)
        self.ones: list[tuple[str, Entry]] = []  # 한 곡 넣기로 넣은 것
        self.assigned: dict[str, str] = {}  # 파일 id → 곡 key
        self.fixed: dict[str, Entry] = {}  # 곡 key → 고친 값
        self.removed: set[str] = set()
        self.picks: dict[str, str] = {}  # 정할 것의 답(classify.Answers)
        self.kept: set[str] = set()  # 그대로 두기를 누른 표기 바꾸기
        self.version = 0
        self._ids = count(1)

    def _new_id(self) -> str:
        return f"f{next(self._ids)}"

    def _changed(self) -> None:
        self.version += 1

    def clear(self) -> None:
        """모두 비운다."""
        version = self.version
        self.__init__()  # noqa: PLC2801 - 처음 상태로 되돌린다
        self.version = version + 1  # 화면이 바뀐 것을 알아보게 판은 계속 는다

    def add_paths(self, paths: list[Path], text_as: str | None = None) -> None:
        """고르거나 놓은 파일을 받는다. 같은 파일을 두 번 받으면 한 번만 둔다.

        Args:
            paths: 파일들.
            text_as: 곡 정보 칸이면 "list", 가사 칸이면 "lyrics".
                주면 txt를 내용으로 가르지 않는다.
        """
        have = {p.path for p in self.files if p.path}
        for path in paths:
            name = unicodedata.normalize("NFC", path.name)
            if path in have:
                continue
            if name.startswith("."):
                continue  # 맥이 만든 숨은 파일(._, .DS_Store)
            if path.is_dir():
                self.refused.append(
                    (name, "폴더는 받지 않아요. 안의 파일을 골라 주세요")
                )
                continue
            suffix = path.suffix.lower()
            try:
                if suffix == ".mp3":
                    with path.open("rb"):
                        pass
                    self.files.append(Picked(self._new_id(), name, "mp3", path))
                elif suffix in ARTS:
                    head = path.read_bytes()[:8]
                    if not (
                        head.startswith(b"\xff\xd8\xff")
                        or head.startswith(b"\x89PNG\r\n\x1a\n")
                    ):
                        self.refused.append((name, "JPEG나 PNG 그림이 아니에요"))
                        continue
                    self.files.append(Picked(self._new_id(), name, "art", path))
                elif suffix == ".txt":
                    kind = text_as or self.hints.pop(name, None)
                    self._add_text(name, decode(path.read_bytes()), path, kind)
                else:
                    self.refused.append((name, KINDS))
            except PermissionError:
                self.refused.append((name, NO_READ))
            except OSError:
                self.refused.append((name, MISSING))
        self._changed()

    def hint(self, kind: str, names: list[str]) -> None:
        """창에 놓은 txt가 어느 칸에 떨어졌는지. 파일이 먼저 왔으면 다시 가른다."""
        names = [unicodedata.normalize("NFC", n) for n in names]
        for name in names:
            found = [p for p in self.files if p.path and p.path.name == name]
            if not found:
                self.hints[name] = kind  # 파일은 곧 온다(app.py의 놓기)
                continue
            if all(p.kind == kind or p.kind not in ("list", "lyrics") for p in found):
                continue
            path = found[0].path
            assert path is not None
            self.files = [p for p in self.files if p.path != path]
            self._add_text(name, decode(path.read_bytes()), path, kind)
        self._changed()

    def _add_text(
        self, name: str, text: str, path: Path | None, kind: str | None = None
    ) -> None:
        if kind == "list" or (kind is None and is_list(text)):
            self.files.append(Picked(self._new_id(), name, "list", path, text))
            return
        parts = split_lyrics(text)
        for head, body in parts:
            label = f"{name} [{head[0]}/{head[1]}]" if head and len(parts) > 1 else name
            self.files.append(Picked(self._new_id(), label, "lyrics", path, body, head))

    def paste(self, kind: str, text: str) -> None:
        """붙여 넣은 노래 목록이나 가사."""
        text = unicodedata.normalize("NFC", text)
        if not text.strip():
            return
        n = sum(1 for p in self.files if p.path is None) + 1
        if kind == "list":
            self.files.append(
                Picked(self._new_id(), f"붙여넣은 목록 {n}", "list", None, text)
            )
        else:
            for head, body in split_lyrics(text):
                label = f"붙여넣은 가사 {n}" + (
                    f" [{head[0]}/{head[1]}]" if head else ""
                )
                self.files.append(
                    Picked(self._new_id(), label, "lyrics", None, body, head)
                )
        self._changed()

    def one(self, entry: Entry, lyrics: str) -> str:
        """한 곡 넣기. 붙여 넣은 가사는 그 곡에 붙는다. 곡 key를 돌려준다."""
        song = f"one{len(self.ones) + 1}"
        self.ones.append((song, entry))
        if lyrics.strip():
            picked = Picked(
                self._new_id(),
                f"{entry.title} 가사",
                "lyrics",
                None,
                lyrics,
                (entry.title, entry.artist),
            )
            self.files.append(picked)
            self.assigned[picked.id] = song
        self._changed()
        return song

    def assign(self, file_id: str, song: str) -> None:
        """짝이 없는 파일을 곡에 붙인다."""
        if not any(p.id == file_id for p in self.files):
            raise Problem("없는 파일이에요")
        self.assigned[file_id] = song
        self._changed()

    def fix(self, song: str, entry: Entry) -> None:
        """곡 한 줄을 고친다."""
        self.fixed[song] = entry
        self._changed()

    def answer(self, question: str, value: str | None) -> None:
        """정할 것에 답한다. None이면 답을 지운다."""
        if value is None:
            self.picks.pop(question, None)
        else:
            self.picks[question] = value
        self._changed()

    def keep(self, rename: str, on: bool) -> None:
        """표기 바꾸기에 그대로 두기를 누르거나 푼다."""
        if on:
            self.kept.add(rename)
        else:
            self.kept.discard(rename)
        self._changed()

    def remove(self, song: str) -> None:
        """곡을 이번 넣기에서 뺀다."""
        self.removed.add(song)
        self._changed()

    def remove_file(self, file_id: str) -> None:
        """파일을 뺀다."""
        self.files = [p for p in self.files if p.id != file_id]
        self.assigned.pop(file_id, None)
        self._changed()

    def plan(self, known: set[tuple[str, str]] = frozenset()) -> Plan:  # type: ignore[assignment]
        """지금 모은 것으로 곡마다 짝짓는다.

        Args:
            known: 보관함에 이미 있는 곡의 (가수, 곡명) 소문자 열쇠.
                있으면 넣을 때 고친다.
        """
        return _pair(self, known)


def _pair(basket: Basket, known: set[tuple[str, str]]) -> Plan:
    files = basket.files
    mp3s: dict[str, list[Picked]] = defaultdict(list)
    arts: dict[str, list[Picked]] = defaultdict(list)
    texts: dict[str, list[Picked]] = defaultdict(list)
    heads: dict[tuple[str, str], list[Picked]] = defaultdict(list)
    for p in files:
        if p.id in basket.assigned:
            continue  # 사람이 곡을 정한 파일은 이름으로 짝짓지 않는다
        if p.kind == "mp3":
            mp3s[key(p.stem)].append(p)
        elif p.kind == "art":
            arts[key(p.stem)].append(p)
        elif p.kind == "lyrics":
            if p.head:  # (곡명, 가수)를 곡의 열쇠와 같은 (가수, 곡명) 차례로 둔다
                heads[key(p.head[1]), key(p.head[0])].append(p)
            else:
                texts[key(p.stem)].append(p)

    songs: list[Planned] = []
    used: set[str] = set()
    for p in files:
        if p.kind != "list":
            continue
        any_line = False
        for no, line in enumerate(p.text.splitlines(), 1):
            if not line.strip():
                continue
            any_line = True
            song = f"{p.id}:{no}"
            try:
                entry = basket.fixed.get(song) or parse_line(line, set(mp3s))
                songs.append(Planned(song, entry, line.strip()))
            except Problem as e:
                songs.append(
                    Planned(
                        song,
                        None,
                        line.strip(),
                        problems=[f"{p.name} {no}번째 줄: {e}"],
                    )
                )
        if any_line:
            used.add(p.id)
    for song, entry in basket.ones:
        songs.append(Planned(song, basket.fixed.get(song, entry), ""))
    songs = [s for s in songs if s.key not in basket.removed]

    by_song: dict[str, list[Picked]] = defaultdict(list)
    for file_id, song in basket.assigned.items():
        found = next((p for p in files if p.id == file_id), None)
        if found:
            by_song[song].append(found)

    seen: dict[tuple[str, str], str] = {}
    # 제목이 같은 곡은 목록에 아직 적지 않은 mp3까지 합쳐 본다
    listed = {key(f"{s.entry.artist}-{s.entry.title}"): s for s in songs if s.entry}
    names = set(mp3s) | set(listed)

    def without_own_lyrics(title: str) -> int:
        """제목이 같은 곡 중 제 가사가 없는 곡 수.

        제 가사는 `곡명(가수)` 파일, `[곡명/가수]` 머리, 사람이 고른 가사다.
        """
        tail = "-" + key(title)
        n = 0
        for name in names:
            if not name.endswith(tail):
                continue
            artist = name.removesuffix(tail)
            s = listed.get(name)
            if s and any(p.kind == "lyrics" for p in by_song.get(s.key, [])):
                continue
            if heads.get((artist, key(title))) or key(f"{title}({artist})") in texts:
                continue
            n += 1
        return n

    for s in songs:
        e = s.entry
        if e is None:
            continue
        mine = by_song.get(s.key, [])
        ident = (key(e.artist), key(e.title))
        if ident in seen:
            s.problems.append(f"같은 곡이 목록에 두 번 있어요({seen[ident]})")
        seen.setdefault(ident, e.title)
        s.exists = (e.artist.lower(), e.title.lower()) in known

        s.mp3 = _choose(
            s,
            "mp3",
            [p for p in mine if p.kind == "mp3"],
            mp3s.get(key(f"{e.artist}-{e.title}"), []),
            MP3_MISSING,
        )
        own = [p for p in mine if p.kind == "lyrics"]
        by_name = heads.get(ident, []) or texts.get(key(f"{e.title}({e.artist})"), [])
        if not own and not by_name and texts.get(key(e.title)):
            if without_own_lyrics(e.title) > 1:
                s.problems.append(
                    "제목이 같은 곡이 있어요."
                    f" 가사 이름을 `{e.title}({e.artist}).txt`로 해 주세요"
                )
            else:
                by_name = texts[key(e.title)]
        s.lyrics = _choose(s, "가사", own, by_name, "가사가 없어요")
        s.art = _choose(
            s,
            "앨범아트",
            [p for p in mine if p.kind == "art"],
            arts.get(key(e.album), []),
            ART_MISSING,
        )
        for p in (s.mp3, s.lyrics, s.art):
            if p:
                used.add(p.id)
        if s.art and s.art.path and (why := unreadable(s.art.path)):
            s.problems.append(why)
        if s.mp3 and s.mp3.path:
            try:
                s.mp3_seconds = mp3_seconds(s.mp3.path)
            except Problem as err:
                s.problems.append(str(err))
            else:
                s.quality = _quality(s.mp3.path)
                s.rate = _rate(s.mp3.path)
                gap = abs(s.mp3_seconds - e.duration_ms / 1000)
                # 48kHz가 아닌 곡은 맞춘 뒤의 길이로 판단한다(classify)
                if gap >= LENGTH_LIMIT_SEC and s.rate is None:
                    s.problems.append(f"적은 길이와 mp3 길이가 {gap:.1f}초 달라요")

    for p in files:
        if p.id in basket.assigned:
            used.add(p.id)
    unused = {p.id for p in files if p.id not in used}
    songs.sort(key=lambda s: not s.problems)  # 안 맞는 곡이 먼저. 나머지는 적은 차례
    return Plan(songs, files, unused, list(basket.refused))


def _choose(
    s: Planned, what: str, own: list[Picked], by_name: list[Picked], missing: str
) -> Picked | None:
    found = own or by_name
    if len(found) > 1:
        s.problems.append(
            f"{what} 파일이 여러 개예요: {', '.join(p.name for p in found)}"
        )
        return None
    if not found:
        s.problems.append(missing)
        return None
    return found[0]


def view(plan: Plan, version: int) -> dict[str, object]:
    """화면에 줄 모양(api.ts의 Plan)."""
    return {
        "version": version,
        "songs": [s.view() for s in plan.songs],
        "files": [
            {"id": p.id, "name": p.name, "kind": p.kind, "unused": p.id in plan.unused}
            for p in plan.files
        ],
        "refused": [{"name": n, "why": w} for n, w in plan.refused],
    }
