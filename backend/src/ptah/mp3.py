"""완성된 mp3를 쓰고, 다시 읽어 DB 값과 견준다.

원본에는 쓰지 않는다. 새 파일에 쓰고, 검사를 통과해야 완성 이름을 준다.
"""

import hashlib
import os
import re
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from mutagen import MutagenError
from mutagen.apev2 import delete as delete_ape
from mutagen.id3 import APIC, ID3, POPM, TALB, TIT2, TPE1, TSOA, TSOP, TSOT, USLT
from mutagen.id3 import delete as delete_id3
from mutagen.mp3 import MP3

RATED_BY = "Windows Media Player 9 Series"  # 윈도우 속성창이 읽는 이름
_UTF16 = 1
_FRONT = 3
_TEXTS: dict[str, Any] = {
    "TIT2": TIT2,
    "TPE1": TPE1,
    "TALB": TALB,
    "TSOT": TSOT,
    "TSOP": TSOP,
    "TSOA": TSOA,
}
_NAMES = {
    "TIT2": "제목",
    "TPE1": "아티스트",
    "TALB": "앨범",
    "TSOT": "제목 정렬",
    "TSOP": "아티스트 정렬",
    "TSOA": "앨범 정렬",
}


class BadMp3(Exception):
    """쓴 파일이 검사를 통과하지 못했다. 완성 폴더는 그대로다."""


@dataclass(frozen=True)
class Tags:
    """mp3 한 곡에 들어갈 값."""

    title: str
    artist: str
    album: str
    lyrics: str
    art: bytes
    mime: str


def file_name(artist: str, title: str) -> str:
    """`<아티스트>-<곡명>.mp3`. 윈도우가 못 쓰는 문자는 공백으로 바꾼다."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", f"{artist}-{title}")
    return unicodedata.normalize("NFC", re.sub(r"\s+", " ", name).strip()) + ".mp3"


def _sound_range(path: Path) -> tuple[int, int]:
    """앞의 ID3v2와 뒤의 APE, ID3v1을 뺀 소리 데이터의 자리."""
    size = path.stat().st_size
    with path.open("rb") as f:
        start = 0
        while (head := f.read(10))[:3] == b"ID3" and len(head) == 10:
            length = 0
            for byte in head[6:]:
                length = length << 7 | byte & 0x7F
            start += 10 + length + (10 if head[5] & 0x10 else 0)
            f.seek(start)
        end = size
        if end - start >= 128:
            f.seek(end - 128)
            end -= 128 * (f.read(3) == b"TAG")
        if end - start >= 32:
            f.seek(end - 32)
            foot = f.read(32)
            if foot[:8] == b"APETAGEX":
                end -= int.from_bytes(foot[12:16], "little")
                end -= 32 * (foot[23] >> 7)  # 머리말이 따로 있으면
    return start, max(start, end)


def sound(path: Path) -> str:
    """태그를 뺀 소리 데이터의 지문."""
    start, end = _sound_range(path)
    digest = hashlib.sha256()
    with path.open("rb") as f:
        f.seek(start)
        left = end - start
        while left and (block := f.read(min(1 << 20, left))):
            digest.update(block)
            left -= len(block)
    return digest.hexdigest()


def sound_size(path: Path) -> int:
    """소리 데이터의 크기. 지문보다 훨씬 빠르다."""
    start, end = _sound_range(path)
    return end - start


def _texts(tags: Tags) -> dict[str, str]:
    names = (tags.title, tags.artist, tags.album)
    return dict(zip(_TEXTS, names * 2, strict=True))


def _write(path: Path, tags: Tags) -> None:
    delete_ape(path)
    delete_id3(path)
    id3 = ID3()
    for frame, value in _texts(tags).items():
        id3.add(_TEXTS[frame](encoding=_UTF16, text=[value]))
    if tags.lyrics:
        text = tags.lyrics
        id3.add(USLT(encoding=_UTF16, lang="kor", desc="", text=text))
    id3.add(
        APIC(encoding=0, mime=tags.mime, type=_FRONT, desc="", data=tags.art),
    )
    id3.add(POPM(email=RATED_BY, rating=255, count=0))
    id3.save(path, v1=0, v2_version=3)


def check(path: Path, tags: Tags) -> list[str]:
    """파일을 다시 읽어 DB와 다른 칸을 모두 알려 준다. 비어 있으면 맞다."""
    try:
        id3 = cast("Any", ID3(path, translate=False))
    except MutagenError as e:
        return [f"태그를 읽을 수 없습니다: {e}"]
    wrong = [] if id3.version[:2] == (2, 3) else ["태그가 v2.3이 아닙니다"]
    for frame, value in _texts(tags).items():
        if [str(t) for f in id3.getall(frame) for t in f.text] != [value]:
            wrong.append(f"{_NAMES[frame]} 값이 다릅니다")
    lyrics = [(f.lang, f.text) for f in id3.getall("USLT")]
    if lyrics != ([("kor", tags.lyrics)] if tags.lyrics else []):
        wrong.append("가사가 다릅니다")
    arts = [(f.type, f.mime, f.data) for f in id3.getall("APIC")]
    if arts != [(_FRONT, tags.mime, tags.art)]:
        wrong.append("앨범아트가 다릅니다")
    if [(f.email, f.rating) for f in id3.getall("POPM")] != [(RATED_BY, 255)]:
        wrong.append("별점이 다릅니다")
    allowed = {*_TEXTS, "USLT", "APIC", "POPM"}
    if extra := sorted({key[:4] for key in id3} - allowed):  # 앨범 음악가도 여기 걸린다
        wrong.append(f"쓰지 않는 칸이 있습니다: {', '.join(extra)}")
    if _sound_range(path)[1] != path.stat().st_size:
        wrong.append("뒤에 옛 태그(ID3v1이나 APE)가 남아 있습니다")
    return wrong


def notes(path: Path) -> list[str]:
    """막지는 않고 알려만 줄 것. 비트레이트는 적힌 값만 본다."""
    rate = cast("Any", MP3(path)).info.bitrate // 1000
    return [] if rate == 320 else [f"{rate}kbps입니다"]


def make(source: Path, target: Path, tags: Tags) -> None:
    """`source`에 태그를 새로 써서 `target`으로 만든다.

    도중에 꺼져도 둘 중 하나는 온전하다.
    """
    part = target.with_name(f".{target.name}.part")
    try:
        shutil.copyfile(source, part)
        _write(part, tags)
        wrong = check(part, tags)
        if sound(part) != sound(source):
            wrong.append("소리 데이터가 달라졌습니다")
        if wrong:
            raise BadMp3(", ".join(wrong))
        with part.open("rb+") as f:
            os.fsync(f.fileno())
        part.replace(target)
    except (OSError, MutagenError) as e:
        raise BadMp3(str(e)) from e
    finally:
        part.unlink(missing_ok=True)
