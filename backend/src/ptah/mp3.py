"""완성된 mp3를 쓰고, 다시 읽어 DB 값과 견준다.

원본에는 쓰지 않는다. 새 파일에 쓰고, 검사를 통과해야 완성 이름을 준다.

인코더 표시(ADR-0014): 태그의 인코더 칸(TSSE, TENC 등)과 ID3v1, APE는 모두 지우고
새로 쓰지 않는다. 첫 프레임의 Xing/Info 머리말 안 9바이트 인코더 이름표가 LAME, Lavf,
Lavc로 시작하면 `LAME` + 0바이트 다섯으로 바꾸고 머리말 CRC-16을 다시 셈한다. 이름표를
비우면 디코더가 앞뒤 무음 정보를 버려 곡이 길어지므로 비우지 않는다. 그 셋이 아니거나
머리말이 없거나 구조가 예상과 다르면 손대지 않는다(뒤 바이트의 뜻을 모른다). 소리
지문(`sound`)은 이 11바이트(이름표 9, CRC 2)를 0으로 보고 셈한다.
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
from mutagen.mp3 import MP3, BitrateMode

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


# ── 첫 프레임의 Xing/Info 머리말과 인코더 이름표
LABEL = b"LAME" + bytes(5)  # 통일한 이름표
_KNOWN = (b"LAME", b"Lavf", b"Lavc")
_FIRST = 2048  # 첫 프레임이 들 만큼(층3 한 프레임은 1,441바이트를 넘지 않는다)
_KBPS = {
    True: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    False: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_HZ = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def crc16(data: bytes) -> int:
    """CRC-16/ARC(다항식 0x8005 반사, 시작 0). LAME과 FFmpeg가 머리말 끝에 쓰는 것."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _info(frame: bytes) -> tuple[int, int] | str:
    """첫 프레임에서 이름표와 CRC의 자리. 찾지 못하면 그 까닭."""
    if len(frame) < 4 or frame[0] != 0xFF or frame[1] & 0xE0 != 0xE0:
        return "머리말 없음"
    version, layer = frame[1] >> 3 & 3, frame[1] >> 1 & 3
    rate_i, hz_i = frame[2] >> 4, frame[2] >> 2 & 3
    if version == 1 or layer != 1 or rate_i in (0, 15) or hz_i == 3:
        return "구조가 다름"
    mpeg1 = version == 3
    kbps, hz = _KBPS[mpeg1][rate_i], _HZ[version][hz_i]
    length = (144 if mpeg1 else 72) * kbps * 1000 // hz + (frame[2] >> 1 & 1)
    mono = frame[3] >> 6 == 3
    side = (17 if mono else 32) if mpeg1 else (9 if mono else 17)
    at = 4 + (0 if frame[1] & 1 else 2) + side  # 보호 비트가 0이면 CRC 2바이트
    if frame[at : at + 4] not in (b"Xing", b"Info"):
        return "머리말 없음"
    flags = int.from_bytes(frame[at + 4 : at + 8], "big")
    if flags & ~0xF:
        return "구조가 다름"
    name = at + 8 + 4 * (flags & 1) + 4 * (flags >> 1 & 1) + 100 * (flags >> 2 & 1)
    name += 4 * (flags >> 3 & 1)
    crc_at = name + 34  # 이름표 9바이트와 뜻이 정해진 25바이트 뒤
    if crc_at + 2 > min(length, len(frame)):
        return "구조가 다름"
    if crc16(frame[:crc_at]) != int.from_bytes(frame[crc_at : crc_at + 2], "big"):
        return "구조가 다름"  # LAME 확장 머리말이 아니다
    return name, crc_at


def info_frame_length(frame: bytes) -> int | None:
    """첫 프레임이 Xing/Info 머리말 프레임이면 그 길이(바이트). 아니면 None."""
    if len(frame) < 4 or frame[0] != 0xFF or frame[1] & 0xE0 != 0xE0:
        return None
    version, layer = frame[1] >> 3 & 3, frame[1] >> 1 & 3
    rate_i, hz_i = frame[2] >> 4, frame[2] >> 2 & 3
    if version == 1 or layer != 1 or rate_i in (0, 15) or hz_i == 3:
        return None
    mpeg1 = version == 3
    kbps, hz = _KBPS[mpeg1][rate_i], _HZ[version][hz_i]
    length = (144 if mpeg1 else 72) * kbps * 1000 // hz + (frame[2] >> 1 & 1)
    mono = frame[3] >> 6 == 3
    side = (17 if mono else 32) if mpeg1 else (9 if mono else 17)
    at = 4 + (0 if frame[1] & 1 else 2) + side
    return length if frame[at : at + 4] in (b"Xing", b"Info") else None


def strip_tags(path: Path) -> None:
    """ID3v2, ID3v1, APE를 모두 지운다. 소리 데이터는 그대로다."""
    delete_ape(path)
    delete_id3(path)


def _label(frame: bytes) -> tuple[int, int] | str:
    """이름표가 LAME, Lavf, Lavc로 시작하면 그 자리. 아니면 손대지 않는 까닭."""
    found = _info(frame)
    if isinstance(found, str):
        return found
    if frame[found[0] : found[0] + 4] not in _KNOWN:
        return "다른 이름표"
    return found


def _first(path: Path, start: int, end: int) -> bytes:
    with path.open("rb") as f:
        f.seek(start)
        return f.read(min(_FIRST, end - start))


def label(path: Path) -> str:
    """인코더 이름표의 상태: 통일됨, 바꿀 것, 또는 손대지 않는 까닭."""
    start, end = _sound_range(path)
    frame = _first(path, start, end)
    found = _label(frame)
    if isinstance(found, str):
        return found
    return "통일됨" if frame[found[0] : found[0] + 9] == LABEL else "바꿀 것"


def _unify(path: Path) -> None:
    """이름표를 `LAME`+0 다섯으로 바꾸고 CRC를 다시 셈한다. 11바이트만 바꾼다."""
    start, end = _sound_range(path)
    frame = bytearray(_first(path, start, end))
    found = _label(bytes(frame))
    if isinstance(found, str):
        return
    name, crc_at = found
    frame[name : name + 9] = LABEL
    frame[crc_at : crc_at + 2] = crc16(bytes(frame[:crc_at])).to_bytes(2, "big")
    with path.open("r+b") as f:
        f.seek(start + name)
        f.write(LABEL)
        f.seek(start + crc_at)
        f.write(frame[crc_at : crc_at + 2])


def _sound_bytes(path: Path) -> bytes:
    """소리 데이터. 이름표와 CRC 11바이트는 0으로 본다(이름표만 다르면 같은 소리)."""
    start, end = _sound_range(path)
    with path.open("rb") as f:
        f.seek(start)
        data = bytearray(f.read(end - start))
    found = _label(bytes(data[:_FIRST]))
    if not isinstance(found, str):
        name, crc_at = found
        data[name : name + 9] = bytes(9)
        data[crc_at : crc_at + 2] = bytes(2)
    return bytes(data)


def sound(path: Path, label_zeroed: bool = True) -> str:
    """태그를 뺀 소리 데이터의 지문. 인코더 이름표와 그 CRC는 0으로 보고 셈한다.

    `label_zeroed=False`는 옛 셈(1.0.0-rc.3까지)이다. 이미 있는 곡을 다시 만들 때
    DB의 옛 값과 견주는 데만 쓴다.
    """
    if not label_zeroed:
        start, end = _sound_range(path)
        digest = hashlib.sha256()
        with path.open("rb") as f:
            f.seek(start)
            left = end - start
            while left and (block := f.read(min(1 << 20, left))):
                digest.update(block)
                left -= len(block)
        return digest.hexdigest()
    return hashlib.sha256(_sound_bytes(path)).hexdigest()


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
    if label(path) == "바꿀 것":
        wrong.append("인코더 이름표가 통일되지 않았습니다")
    return wrong


def quality(path: Path) -> str | None:
    """320kbps가 아니면 실제 값("192kbps예요"). VBR은 평균이라고 적는다. 막지 않는다."""
    info = cast("Any", MP3(path)).info
    rate = round(info.bitrate / 1000)
    if info.bitrate_mode == BitrateMode.VBR:
        return f"평균 {rate}kbps예요(VBR)"
    return None if rate == 320 else f"{rate}kbps예요"


def notes(path: Path) -> list[str]:
    """막지는 않고 알려만 줄 것."""
    return [q] if (q := quality(path)) else []


def _same_sound(source: Path, made: Path) -> bool:
    """이름표와 CRC 11바이트 말고 소리 바이트가 모두 같은가(다시 인코딩하지 않는다)."""
    a, b = _sound_bytes(source), _sound_bytes(made)
    return len(a) == len(b) and a == b


def make(source: Path, target: Path, tags: Tags) -> None:
    """`source`에 태그를 새로 써서 `target`으로 만든다.

    도중에 꺼져도 둘 중 하나는 온전하다.
    """
    part = target.with_name(f".{target.name}.part")
    try:
        shutil.copyfile(source, part)
        _write(part, tags)
        _unify(part)
        wrong = check(part, tags)
        if not _same_sound(source, part):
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
