"""외장 SSD와 그 안의 폴더를 찾는다.

SSD 이름이나 경로를 코드에 적지 않는다. 꽂힌 저장 장치 중 맨 위에 `노래raw`나 `ptah`
폴더가 있는 것을 쓴다. 폴더를 바꾸면 SSD의 `ptah/folders.json`에 적으므로 맥을
포맷해도 남는다.
"""

import json
import os
import unicodedata
from dataclasses import dataclass
from pathlib import Path

VOLUMES = Path("/Volumes")
RAW = "노래raw"
DONE = "노래"
OWN = "ptah"  # 백업과 설정. 음원 폴더와 섞지 않는다


class NoHome(Exception):
    """SSD나 폴더를 하나로 정하지 못했다."""


@dataclass(frozen=True)
class Folders:
    """가져올 곳과 완성된 mp3를 둘 곳."""

    raw: Path
    done: Path


def child(folder: Path, name: str) -> Path:
    """한글 이름이 자모로 나뉘어 저장됐어도 찾는다. 없으면 적은 이름 그대로."""
    if folder.is_dir():
        for path in folder.iterdir():
            if unicodedata.normalize("NFC", path.name) == name:
                return path
    return folder / name


def find_home() -> Path:
    """SSD의 맨 위. `PTAH_HOME`이 있으면 그곳을 쓴다."""
    if fixed := os.environ.get("PTAH_HOME"):
        if not Path(fixed).is_dir():
            raise NoHome(f"폴더가 없습니다: {fixed}")
        return Path(fixed)
    found = [
        disk
        for disk in sorted(VOLUMES.iterdir() if VOLUMES.is_dir() else [])
        if not disk.is_symlink()  # 맥의 기본 디스크
        and any(child(disk, name).is_dir() for name in (RAW, OWN))
    ]
    if not found:
        raise NoHome(f"SSD를 찾지 못했습니다. 맨 위에 {RAW} 폴더가 있는지 보세요")
    if len(found) > 1:
        raise NoHome("SSD가 여러 개입니다: " + ", ".join(map(str, found)))
    return found[0]


def _settings(home: Path) -> Path:
    return home / OWN / "folders.json"


def folders(home: Path) -> Folders:
    """정해 둔 폴더. 없으면 SSD 맨 위의 `노래raw`와 `노래`."""
    saved: dict[str, str] = {}
    if (path := _settings(home)).is_file():
        saved = json.loads(path.read_text(encoding="utf-8"))

    def at(name: str) -> Path:
        # SSD 안은 상대 경로라 SSD 이름이 바뀌어도 맞는다
        *parents, last = Path(name).parts
        return child(home.joinpath(*parents), last)

    return Folders(at(saved.get("raw", RAW)), at(saved.get("done", DONE)))


def set_folders(home: Path, raw: Path, done: Path) -> Folders:
    """폴더를 바꾼다. 한쪽이 다른 쪽 안에 있으면 받지 않는다."""
    raw, done = raw.resolve(), done.resolve()
    for folder in (raw, done):
        if not folder.is_dir():
            raise NoHome(f"폴더가 없습니다: {folder}")
    if raw.is_relative_to(done) or done.is_relative_to(raw):
        raise NoHome("두 폴더는 서로 밖에 있어야 합니다")
    root = home.resolve()

    def name(folder: Path) -> str:
        inside = folder.is_relative_to(root)
        text = str(folder.relative_to(root) if inside else folder)
        return unicodedata.normalize("NFC", text) if inside else text

    path = _settings(home)
    path.parent.mkdir(exist_ok=True)
    text = json.dumps({"raw": name(raw), "done": name(done)}, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")
    return folders(home)
