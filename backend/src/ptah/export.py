"""완성된 mp3를 고른 폴더로 내려받는다.

받은 내용의 sha256이 R2의 이름과 같아야 제 이름을 준다. 이미 있는 파일은 덮어써도 된다고
했을 때만 바꾼다. 받다가 멈추면 옆의 임시 파일만 지운다.
"""

import logging
import os
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from . import mp3
from .cloud import CloudProblem, Offline, Store

log = logging.getLogger("ptah.export")
NO_WRITE = "이 폴더에 쓸 수 없어요. 다른 폴더를 골라 주세요"
COULD_NOT_WRITE = "이 폴더에 쓰지 못했어요. 남은 자리와 폴더를 보고 다시 해 주세요"


@dataclass(frozen=True)
class Item:
    """내보낼 곡 하나."""

    track_id: int
    name: str
    key: str


@dataclass(frozen=True)
class Sent:
    """한 곡의 결과."""

    name: str
    did: str  # 받음, 건너뜀, 실패
    why: str = ""


def finished(store: Store, ids: list[int] | None = None) -> list[Item]:
    """내보낼 수 있는 곡(완성본이 있는 곡). ids가 있으면 그 곡만."""
    wanted = set(ids) if ids is not None else None
    return [
        Item(r["track_id"], mp3.file_name(r["artist"], r["title"]), r["mp3_key"])
        for r in store.rows("finished")
        if wanted is None or r["track_id"] in wanted
    ]


def existing(items: list[Item], folder: Path) -> list[str]:
    """폴더에 이미 있는 이름. 내보내기 전에 덮어쓸지 묻는 데 쓴다."""
    return [i.name for i in items if (folder / i.name).exists()]


def export(
    store: Store, items: list[Item], folder: Path, *, overwrite: bool
) -> Iterator[Sent]:
    """곡마다 받아 폴더에 둔다."""
    if not folder.is_dir():
        raise CloudProblem("고른 폴더가 없어요. 다시 골라 주세요")
    for item in items:
        target = folder / item.name
        if target.exists() and not overwrite:
            yield Sent(item.name, "건너뜀", "같은 이름의 파일이 있어요")
            continue
        part = folder / f".{item.name}.part"
        failed: Exception | None = None
        try:
            with part.open("wb") as f:
                store.download(item.key, f)  # 받은 내용의 sha256을 이름과 견준다
                f.flush()
                os.fsync(f.fileno())
            part.replace(target)
        except (CloudProblem, OSError) as e:
            failed = e
        finally:
            # 실패를 알리기 전에 지운다. 쓸 수 없는 폴더에는 만들지도 못했다
            with suppress(OSError):
                part.unlink(missing_ok=True)
        if isinstance(failed, CloudProblem):
            yield Sent(item.name, "실패", str(failed))
            if isinstance(failed, Offline):
                return  # 인터넷이 끊기면 나머지도 못 받는다
        elif isinstance(failed, PermissionError):
            yield Sent(item.name, "실패", NO_WRITE)
        elif failed is not None:  # 디스크가 찼거나 폴더가 사라졌다. 원문은 기록에만
            log.warning("내보내기 실패 %s: %s", item.name, failed)
            yield Sent(item.name, "실패", COULD_NOT_WRITE)
        else:
            yield Sent(item.name, "받음")
