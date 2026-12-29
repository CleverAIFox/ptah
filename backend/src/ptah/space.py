"""용량과 고아 객체(ADR-0014).

- 용량은 DB에 적힌 크기가 아니라 버킷의 실제 목록으로 센다. 목록의 크기 합에, 이번에
  올릴 것과 다른 일이 올리는 중인 것(진행 기록의 ``upload_bytes``)을 더한다. 이미 버킷에
  있는 이름은 두 번 세지 않는다. 19GB에서 알리고 19,900,000,000바이트를 넘으면 막는다.
  버킷의 어림 크기(approximateSize)는 쓰지 않는다.
- 덜 끝난 나눠 올리기는 하루가 지나면 치운다.
- 고아 객체(DB도 되돌리기 기록도 진행 기록도 가리키지 않는 것)는 만든 지 24시간이
  지나면 지운다. 다음 셋이면 지우지 않고 알린다: DB를 읽지 못함, DB에 곡이 0개인데
  버킷에 파일이 있음, 지울 것이 전체의 10%를 넘음.
- DB에는 있는데 버킷에 없는 mp3는 바로 알린다.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import jobs
from .library import GB, MP3_BLOCK, MP3_WARN, Full, Library
from .objects import Objects

log = logging.getLogger("ptah.space")

ORPHAN_AGE = 24 * 3600
ORPHAN_SHARE = 0.10
UPLOAD_AGE = 24 * 3600


def uploading(jobs_dir: Path | None, mine: str = "") -> dict[str, int]:
    """다른 일이 올리는 중인 mp3와 크기(진행 기록에서)."""
    out: dict[str, int] = {}
    for id in jobs.records(jobs_dir):
        if id == mine:
            continue
        try:
            raw = jobs.Work(id, jobs_dir).load()
        except OSError, ValueError:
            continue
        out.update({str(k): int(v) for k, v in raw.get("upload_bytes", {}).items()})
    return out


def used(
    listing: Mapping[str, int], adding: Mapping[str, int], others: Mapping[str, int]
) -> int:
    """버킷의 크기 합 + 이번에 올릴 것 + 올리는 중인 것. 이미 있는 이름은 한 번만."""
    extra = {k: v for k, v in {**others, **adding}.items() if k not in listing}
    return sum(listing.values()) + sum(extra.values())


def room(
    objects: Objects,
    adding: Mapping[str, int],
    jobs_dir: Path | None = None,
    mine: str = "",
) -> int:
    """올려도 되는지 본다. 올린 뒤의 크기를 돌려준다.

    Raises:
        Full: 19,900,000,000바이트를 넘는다.
    """
    total = used(objects.list(), adding, uploading(jobs_dir, mine))
    if total > MP3_BLOCK:
        raise Full(
            f"보관함이 {MP3_BLOCK / GB:.1f}GB를 넘어요. 곡을 지운 뒤 다시 해 주세요"
        )
    return total


def view(listing: Mapping[str, int], jobs_dir: Path | None = None) -> dict[str, int]:
    """화면에 보일 쓰는 양(api.ts의 usage)."""
    return {
        "bytes": used(listing, {}, uploading(jobs_dir)),
        "files": len(listing),
        "warn": MP3_WARN,
        "block": MP3_BLOCK,
    }


@dataclass
class Tidied:
    """고아 정리의 결과."""

    deleted: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # DB에 있는데 버킷에 없음
    aborted: int = 0  # 치운 나눠 올리기


def tidy(
    lib: Library,
    objects: Objects,
    jobs_dir: Path | None = None,
    now: float | None = None,
) -> Tidied:
    """덜 끝난 나눠 올리기와 고아 객체를 치운다. 지키는 조건이면 알리기만 한다."""
    from .edits import keep_keys

    now = time.time() if now is None else now
    done = Tidied()
    try:
        done.aborted = objects.abort_uploads(UPLOAD_AGE)
    except Exception as e:  # noqa: BLE001 - 다음에 켤 때 다시 한다
        log.warning("나눠 올리기를 치우지 못함: %s", e)
    try:
        listing = objects.list_times()
    except Exception as e:  # noqa: BLE001
        done.alerts.append(f"Object Storage의 목록을 읽지 못해 정리하지 않았어요({e})")
        return done
    try:
        songs = lib.track_count()
        in_db = lib.mp3_keys()
        keep = keep_keys(lib, jobs_dir)
    except Exception as e:  # noqa: BLE001
        done.alerts.append(f"DB를 읽지 못해 고아 정리를 하지 않았어요({e})")
        return done
    done.missing = sorted(k for k in in_db if k not in listing)
    if done.missing:
        done.alerts.append(
            f"보관함에 없는 mp3가 {len(done.missing)}개 있어요. 백업에서 되살려야 해요"
        )
    if songs == 0 and listing:
        done.alerts.append(
            f"DB에 곡이 없는데 Object Storage에 파일이 {len(listing)}개 있어"
            " 지우지 않았어요"
        )
        return done
    orphans = sorted(
        k
        for k, (_size, made) in listing.items()
        if k not in keep and now - made > ORPHAN_AGE
    )
    if len(orphans) > ORPHAN_SHARE * len(listing):
        done.alerts.append(
            f"아무도 쓰지 않는 파일이 {len(orphans)}개로 전체({len(listing)}개)의 10%를"
            " 넘어 지우지 않았어요"
        )
        return done
    if orphans:
        objects.delete(orphans)
        done.deleted = orphans
        log.info("고아 객체 %d개를 지움", len(orphans))
    return done
