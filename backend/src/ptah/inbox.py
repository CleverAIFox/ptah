"""노래.txt와 세 폴더(노래, 가사, 앨범아트)를 읽어 한 곡씩 짝짓는다.

짝이 하나로 정해지지 않으면 고르지 않고 이유를 남긴다.
"""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from mutagen.mp3 import MP3, HeaderNotFoundError

from .home import child
from .lyrics import decode

LENGTH_LIMIT_SEC = 1  # 이보다 작아야 한다. 딱 1초 차이도 받지 않는다
_FORBIDDEN = re.compile(r'[\\/:*?"<>|\s]')
_LINE = re.compile(
    r"^(?P<head>.+?)///(?P<min>\d{1,2}):(?P<sec>[0-5]\d)(?:////(?P<source>애플|벅스))?$"
)


class Problem(Exception):
    """이 곡을 넣지 못하는 이유."""


@dataclass(frozen=True)
class Entry:
    """노래.txt의 한 줄."""

    line_no: int
    title: str
    artist: str
    album: str
    duration_ms: int
    source: str


@dataclass(frozen=True)
class Song:
    """DB에 넣을 준비가 끝난 한 곡."""

    entry: Entry
    lyrics_raw: str
    art: bytes


@dataclass
class Report:
    """짝짓기 결과."""

    songs: list[Song] = field(default_factory=list)
    problems: list[tuple[int, str, str]] = field(
        default_factory=list
    )  # 줄 번호, 곡, 이유


def key(name: str) -> str:
    """공백, 금지 문자, 대소문자, 자모 분리 차이를 없앤 비교용 이름."""
    return _FORBIDDEN.sub("", unicodedata.normalize("NFC", name)).casefold()


def _index(folder: Path, suffixes: set[str]) -> dict[str, list[Path]]:
    found: dict[str, list[Path]] = defaultdict(list)
    if not folder.is_dir():
        raise Problem(f"폴더가 없습니다: {folder}")
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() in suffixes and not path.name.startswith("."):
            found[key(path.stem)].append(path)
    return found


def parse_line(line_no: int, line: str, mp3_keys: set[str]) -> Entry:
    """`곡명/아티스트//앨범///4:23` 한 줄을 읽는다. 출처가 없으면 애플이다."""
    m = _LINE.match(unicodedata.normalize("NFC", line).strip())
    if not m:
        raise Problem("`곡명/아티스트//앨범///분:초` 모양이 아닙니다")
    parts = m["head"].split("//")
    if len(parts) != 2:
        raise Problem("`//`는 앨범명 앞에 한 번만 있어야 합니다")
    names, album = parts[0].strip(), parts[1].strip()
    cuts = [i for i, ch in enumerate(names) if ch == "/"]
    pairs = [(names[:i].strip(), names[i + 1 :].strip()) for i in cuts]
    if len(pairs) > 1:  # AC/DC처럼 이름에 /가 있으면 mp3 파일 이름으로 가린다
        pairs = [(t, a) for t, a in pairs if key(f"{a}-{t}") in mp3_keys]
        if len(pairs) != 1:
            raise Problem("이름에 `/`가 있습니다. mp3 파일 이름을 확인하세요")
    if not pairs or not all((*pairs[0], album)):
        raise Problem("곡명, 아티스트, 앨범 중 빈칸이 있습니다")
    title, artist = pairs[0]
    ms = (int(m["min"]) * 60 + int(m["sec"])) * 1000
    return Entry(line_no, title, artist, album, ms, m["source"] or "애플")


def _one(paths: list[Path], what: str) -> Path:
    if len(paths) > 1:
        raise Problem(
            f"{what} 파일이 여러 개입니다: {', '.join(p.name for p in paths)}"
        )
    return paths[0]


def _check_mp3(e: Entry, mp3s: dict[str, list[Path]], raw_key: str = "") -> None:
    """mp3가 하나 있고 길이 차이가 1초 미만인지 본다.

    raw_key가 없으면 `<아티스트>-<곡명>.mp3`로 찾는다. 화면에서 이름을 고친 곡은
    처음 넣을 때의 이름(raw_key)으로 찾는다.
    """
    full = raw_key or key(f"{e.artist}-{e.title}")
    if full not in mp3s:
        raise Problem(f"mp3가 없습니다: {e.artist}-{e.title}.mp3")
    mp3 = _one(mp3s[full], "mp3")
    try:
        actual = MP3(mp3).info.length
    except HeaderNotFoundError:
        raise Problem("mp3를 읽을 수 없습니다") from None
    gap = abs(actual - e.duration_ms / 1000)
    if gap >= LENGTH_LIMIT_SEC:
        raise Problem(f"적은 길이와 mp3 길이가 {gap:.1f}초 다릅니다")


def check_mp3(root: Path, e: Entry, raw_key: str = "") -> None:
    """가져올 곳의 `노래` 폴더에서 이 곡의 mp3를 찾아 길이를 본다."""
    _check_mp3(e, _index(child(root, "노래"), {".mp3"}), raw_key)


def put_mp3(root: Path, artist: str, title: str, data: bytes) -> Path:
    """화면에서 놓은 mp3를 `노래/<아티스트>-<곡명>.mp3`로 새로 저장한다.

    이미 있는 파일은 덮어쓰지 않는다. 있던 파일은 읽기만 한다는 규칙을 지킨다.
    """
    from .mp3 import file_name

    folder = child(root, "노래")
    name = file_name(artist, title)
    folder.mkdir(exist_ok=True)
    if key(name.removesuffix(".mp3")) in _index(folder, {".mp3"}):
        raise Problem(f"같은 이름의 mp3가 이미 있습니다: {name}")
    part = folder / f".{name}.part"
    part.write_bytes(data)
    try:
        MP3(part)
    except HeaderNotFoundError:
        part.unlink()
        raise Problem("mp3로 읽을 수 없는 파일입니다") from None
    target = folder / name
    part.rename(target)
    return target


def mp3_length(root: Path, artist: str, title: str) -> float | None:
    """`노래` 폴더의 `<아티스트>-<곡명>.mp3` 길이(초). 하나로 정해지지 않으면 None."""
    found = _index(child(root, "노래"), {".mp3"}).get(key(f"{artist}-{title}"), [])
    if len(found) != 1:
        return None
    try:
        return MP3(found[0]).info.length
    except HeaderNotFoundError:
        return None


def one_song(root: Path, line: str, lyrics_raw: str, art: bytes) -> Song:
    """화면에서 넣은 한 곡. `노래.txt`의 한 줄과 같은 규칙으로 읽는다.

    Args:
        root: 가져올 곳. mp3는 그 안의 `노래` 폴더에서 찾는다.
        line: `곡명/아티스트//앨범///분:초` 모양의 한 줄.
        lyrics_raw: 붙여 넣은 가사.
        art: 앨범아트 그림의 바이트.

    Returns:
        DB에 넣을 곡.

    Raises:
        Problem: 이 곡을 넣지 못하는 이유.
    """
    mp3s = _index(child(root, "노래"), {".mp3"})
    e = parse_line(1, line, set(mp3s))
    _check_mp3(e, mp3s)
    if not art:
        raise Problem("앨범아트 파일이 없습니다")
    return Song(e, lyrics_raw, art)


def read_inbox(root: Path) -> Report:
    """폴더를 읽기만 한다. 파일을 옮기거나 지우지 않는다."""
    mp3s = _index(child(root, "노래"), {".mp3"})
    texts = _index(child(root, "가사"), {".txt"})
    arts = _index(child(root, "앨범아트"), {".jfif", ".jpg", ".jpeg", ".png"})
    report = Report()

    entries: list[Entry] = []
    seen: dict[tuple[str, str], int] = {}
    for no, line in enumerate(
        decode(child(root, "노래.txt").read_bytes()).splitlines(), 1
    ):
        if not line.strip():
            continue
        try:
            e = parse_line(no, line, set(mp3s))
            identity = (key(e.artist), key(e.title))
            if identity in seen:
                raise Problem(f"{seen[identity]}번째 줄과 같은 곡입니다")
            seen[identity] = no
            entries.append(e)
        except Problem as p:
            report.problems.append((no, line.strip(), str(p)))

    # 노래.txt에 아직 적지 않은 곡도 알아채도록 mp3 폴더까지 합쳐서 본다.
    songs = set(mp3s) | {key(f"{e.artist}-{e.title}") for e in entries}

    def without_own_lyrics(title: str) -> int:
        """제목이 같은 곡 중 `곡명(아티스트명).txt`가 없는 곡 수."""
        tail = "-" + key(title)
        artists = [k.removesuffix(tail) for k in songs if k.endswith(tail)]
        return sum(f"{key(title)}({a})" not in texts for a in artists)

    for e in entries:
        try:
            _check_mp3(e, mp3s)

            own_text = key(f"{e.title}({e.artist})")
            if own_text in texts:
                text = _one(texts[own_text], "가사")
            elif key(e.title) in texts:
                if without_own_lyrics(e.title) > 1:
                    raise Problem(
                        f"제목이 겹칩니다. 가사 이름: {e.title}({e.artist}).txt"
                    )
                text = _one(texts[key(e.title)], "가사")
            else:
                raise Problem("가사 파일이 없습니다")

            if key(e.album) not in arts:
                raise Problem("앨범아트 파일이 없습니다")
            art = _one(arts[key(e.album)], "앨범아트")

            report.songs.append(Song(e, decode(text.read_bytes()), art.read_bytes()))
        except Problem as p:
            report.problems.append((e.line_no, f"{e.artist} - {e.title}", str(p)))

    report.problems.sort()
    return report
