"""곡을 고치고, 지우고, 되돌린다.

mp3는 DB의 산출물이므로 값이 바뀌면 다시 만든다(ADR-0013).

- 여러 곡을 고치면 mp3를 동시에 몇 곡씩 다시 만들어 올린다.
  하나라도 실패하면 모두 취소하고 올린 mp3를 치운다.
  다 되면 한 트랜잭션으로 DB를 바꾼다.
- 태그 값이 그대로인 곡(길이, 출처만 바뀜)은 mp3를 다시 만들지 않는다.
- 되돌리기는 옛 값과 옛 mp3로 돌아간다. 새로 만들었던 mp3는 치운다.
- 중간 파일은 ``~/Library/Caches/Ptah/work/edit-<때>/``에만 두고 끝나면 지운다.
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from . import mp3
from .batch import WORK, new_id
from .finish import fingerprint
from .ingest import mp3_seconds
from .library import Change, EditRow, Library, Mp3, Refused, Undone
from .lyrics import normalize
from .objects import Objects, sha256_file

AT_ONCE = 3


class EditProblem(Exception):
    """고치지 못했다. 아무것도 바뀌지 않았다."""


@dataclass(frozen=True)
class Planned:
    """한 곡이 어떻게 바뀌는지. 저장하기 전에 화면에 보인다."""

    track_id: int
    field: str
    before: str
    after: str


def preview(rows: Sequence[dict[str, Any]], change: Change) -> list[Planned]:
    """바뀌는 칸만. 비운 칸은 그대로라 나오지 않는다."""
    out: list[Planned] = []
    for r in rows:
        for name in ("title", "artist", "album"):
            new = getattr(change, name)
            if new is not None and new != r[name]:
                out.append(Planned(r["track_id"], name, str(r[name]), new))
        if change.art is not None:
            sha = hashlib.sha256(change.art).hexdigest()
            if sha != r["art_sha256"]:
                out.append(Planned(r["track_id"], "art", "", ""))
        if change.lyrics is not None and change.lyrics != (r.get("lyrics") or ""):
            out.append(Planned(r["track_id"], "lyrics", "", ""))
    return out


def clean_change(change: Change) -> Change:
    """빈 칸은 그대로 두고, 적은 값의 앞뒤 공백을 지우고, 가사를 규칙대로 다듬는다."""

    def name(v: str | None) -> str | None:
        return v.strip() or None if v is not None else None

    lyrics = change.lyrics
    raw = change.lyrics_raw
    if lyrics is not None:
        lyrics = normalize(lyrics)
        if not lyrics:  # 가사를 다 지우면 연주곡이다
            raw = ""
    return replace(
        change,
        title=name(change.title),
        artist=name(change.artist),
        album=name(change.album),
        lyrics=lyrics,
        lyrics_raw=raw,
    )


def _tags(row: dict[str, Any], change: Change, art: bytes, mime: str) -> mp3.Tags:
    lyrics = change.lyrics if change.lyrics is not None else (row["lyrics"] or "")
    return mp3.Tags(
        change.title or row["title"],
        change.artist or row["artist"],
        change.album or row["album"],
        lyrics,
        art,
        mime,
    )


def _rebuild(
    lib: Library,
    objects: Objects,
    folder: Path,
    row: dict[str, Any],
    change: Change,
    uploaded: list[str],
) -> Mp3:
    if change.art is not None:
        art, mime = change.art, str(change.art_mime)
    else:
        found = lib.art(int(row["album_id"]))
        if found is None:
            raise EditProblem("앨범아트를 찾지 못했어요")
        art, mime = found
    tags = _tags(row, change, art, mime)
    want = fingerprint(tags, hashlib.sha256(art).hexdigest())
    if want == row["mp3_tags"]:
        return Mp3(
            row["mp3_key"], row["mp3_bytes"], row["mp3_ms"], want, row["sound_sha256"]
        )
    source = folder / f"{row['track_id']}-source.mp3"
    target = folder / f"{row['track_id']}.mp3"
    objects.download(str(row["mp3_key"]), source)
    try:
        mp3.make(source, target, tags)  # 다시 읽어 태그를 견주고 소리가 같은지 본다
    except mp3.BadMp3 as e:
        raise EditProblem(f"{row['artist']} - {row['title']}: {e}") from e
    if mp3.sound(target) != row["sound_sha256"]:
        raise EditProblem(f"{row['artist']} - {row['title']}: 소리 데이터가 달라요")
    key = sha256_file(target)
    size = objects.put(key, target)
    uploaded.append(key)
    ms = round(mp3_seconds(target) * 1000)
    source.unlink(missing_ok=True)
    target.unlink(missing_ok=True)
    return Mp3(key, size, ms, want, str(row["sound_sha256"]))


def edit(
    lib: Library,
    objects: Objects,
    track_ids: Sequence[int],
    change: Change,
    edits: dict[int, Sequence[EditRow]] | None = None,
    progress: Callable[[int, int], None] = lambda _d, _t: None,
    root: Path = WORK,
) -> int:
    """여러 곡을 고치고 mp3를 다시 만든다. 되돌리기 번호를 돌려준다.

    Raises:
        EditProblem: 한 곡이라도 실패했다. 아무것도 바뀌지 않았다.
    """
    change = clean_change(change)
    rows = []
    for track_id in sorted(set(track_ids)):
        row = lib.song(track_id)
        if row is None:
            raise EditProblem("없는 곡이 있어요")
        rows.append(row)
    if not rows:
        raise EditProblem("고를 곡이 없어요")
    folder = root / f"edit-{new_id()}"
    folder.mkdir(parents=True, mode=0o700)
    uploaded: list[str] = []
    try:
        lib.room(sum(int(r["mp3_bytes"]) for r in rows))
        done = 0
        made: dict[int, Mp3] = {}
        with ThreadPoolExecutor(AT_ONCE) as pool:
            jobs = {
                r["track_id"]: pool.submit(
                    _rebuild, lib, objects, folder, r, change, uploaded
                )
                for r in rows
            }
            for track_id, job in jobs.items():
                made[track_id] = job.result()  # 하나라도 실패하면 여기서 던진다
                done += 1
                progress(done, len(rows))
        return lib.edit([r["track_id"] for r in rows], change, made, edits)
    except Exception as e:
        keep = lib.mp3_keys()
        objects.delete([k for k in uploaded if k not in keep])
        if isinstance(e, Refused | EditProblem):
            raise EditProblem(str(e)) from e
        raise
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def delete(lib: Library, track_ids: Sequence[int]) -> int:
    """곡을 지운다. 7일 안에는 되돌린다."""
    try:
        return lib.delete(track_ids)
    except Refused as e:
        raise EditProblem(str(e)) from e


def undo(lib: Library, objects: Objects, change_set_id: int) -> Undone:
    """되돌리고, 이제 아무것도 가리키지 않는 새 mp3를 치운다."""
    try:
        done = lib.undo(change_set_id)
    except Refused as e:
        raise EditProblem(str(e)) from e
    objects.delete(done.orphans)
    return done


def purge(lib: Library, objects: Objects) -> int:
    """7일이 지난 것을 지운다. 지운 mp3 수."""
    done = lib.purge()
    objects.delete(done.orphans)
    return len(done.orphans)
