"""다듬은 곡을 완성된 mp3로 만들어 R2에 둔다. 이미 맞는 곡은 건너뛴다.

넣은 mp3(또는 지난 완성본)를 받아 태그만 새로 쓰고, 다시 읽어 D1 값과 견주고,
소리 지문이 넣은 mp3와 같은지 본 뒤에 올린다. 올린 파일의 sha256은 R2가 확인한다.
"""

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field

from . import jobs, mp3
from .cloud import Store, step

# 태그를 쓰는 방법을 바꾸면 1 올린다. 오르면 모든 완성본을 다시 쓴다
# 2: 인코더 이름표 통일과 그 11바이트를 0으로 보는 소리 지문(ADR-0014)
# 3: 48kHz가 아닌 곡은 48kHz로 맞춘 소리로 만든다(resample, ADR-0014)
MP3_VERSION = 3


@dataclass(frozen=True)
class Made:
    """한 곡의 결과."""

    name: str
    did: str  # 만듦, 고침, 그대로, 실패
    notes: list[str] = field(default_factory=list)


def fingerprint(tags: mp3.Tags, art_key: str) -> str:
    """완성본에 쓸 태그 값의 지문. D1의 mp3_tags와 같으면 다시 쓰지 않는다."""
    values = [
        MP3_VERSION,
        tags.title,
        tags.artist,
        tags.album,
        tags.lyrics,
        art_key,
        tags.mime,
    ]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def ready(store: Store) -> list[int]:
    """완성본을 만들 수 있는 곡.

    도장이 있고, 가사를 다듬었고, 판정을 기다리는 말이 없다.
    """
    return [r["track_id"] for r in store.rows("ready_ids")]


def finish_all(store: Store, only: list[int] | None = None) -> Iterator[Made]:
    """다듬은 곡만 만든다. 다시 돌리면 달라진 곡만 다시 쓴다."""
    for track_id in only if only is not None else ready(store):
        row = store.one("ready_one", track_id=track_id)
        if row is None:  # 그사이 바뀐 곡
            continue
        yield finish_one(store, row)


def finish_one(store: Store, row: dict[str, object]) -> Made:
    """한 곡의 완성본을 만든다. 실패해도 지난 완성본은 그대로다."""
    title, artist = str(row["title"]), str(row["artist"])
    name = mp3.file_name(artist, title)
    art_key = str(row["art_key"])
    art = store.get(art_key)
    tags = mp3.Tags(
        title, artist, str(row["album"]), str(row["lyrics"]), art, str(row["art_mime"])
    )
    want = fingerprint(tags, art_key)
    if row["mp3_done"] and row["mp3_tags"] == want:
        return Made(name, "그대로")
    with jobs.scratch("완성") as work:
        source = work / "source.mp3"
        target = work / "done.mp3"
        with source.open("wb") as f:
            store.download(str(row["mp3_key"]), f)
        try:
            mp3.make(
                source, target, tags
            )  # 다시 읽어 태그를 견주고, 소리가 같은지 본다
            if mp3.sound(target) != row["sound_sha256"]:
                raise mp3.BadMp3("넣은 mp3와 소리 데이터가 달라요")
        except mp3.BadMp3 as e:
            return Made(name, "실패", [str(e)])
        notes = mp3.notes(target)
        stored = store.put(target)
    done = store.run(
        step(
            "finish_mp3",
            track_id=row["track_id"],
            mp3_key=stored.key,
            sound=row["sound_sha256"],
            tags=want,
        )
    )
    if not done[0].changes:
        return Made(name, "실패", ["그사이 곡이 바뀌었어요. 다시 해 주세요"])
    return Made(name, "고침" if row["mp3_done"] else "만듦", notes)
