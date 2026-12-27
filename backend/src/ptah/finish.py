"""DB의 곡을 완성 폴더의 mp3로 만든다. 이미 맞는 파일은 건너뛴다."""

import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from . import mp3
from .home import Folders, child
from .inbox import key

_READY = """
SELECT t.track_id, t.title, t.artist, a.title, t.lyrics, a.art, a.art_mime,
       t.raw_key, t.done_name
FROM track t JOIN album a USING (album_id)
WHERE t.verified_at IS NOT NULL AND t.lyrics_made IS NOT NULL
  AND NOT EXISTS (
    SELECT 1 FROM lyrics_edit e
    WHERE e.track_id = t.track_id AND e.applied AND e.verdict IS NULL)
ORDER BY t.track_id
"""


@dataclass(frozen=True)
class Made:
    """한 곡의 결과."""

    name: str
    did: str  # 만듦, 고침, 그대로, 실패
    notes: list[str] = field(default_factory=list)


def _names(folder: Path) -> dict[str, Path]:
    if not folder.is_dir():
        return {}
    return {
        key(p.stem): p
        for p in folder.iterdir()
        if p.suffix.lower() == ".mp3" and not p.name.startswith(".")
    }


def finish_all(conn: psycopg.Connection, where: Folders) -> Iterator[Made]:
    """다듬은 곡만 만든다. 다시 돌리면 달라진 곡만 다시 쓴다.

    raw를 지운 곡은 완성 파일의 소리를 그대로 쓴다.
    """
    raws, done = _names(child(where.raw, "노래")), _names(where.done)
    where.done.mkdir(exist_ok=True)
    # 앨범아트가 커서 한꺼번에 올리지 않는다
    with conn.transaction(), conn.cursor(name="ready") as rows:
        rows.itersize = 20
        for (
            track_id,
            title,
            artist,
            album,
            lyrics,
            art,
            mime,
            raw_key,
            done_name,
        ) in rows.execute(_READY):
            tags = mp3.Tags(title, artist, album, lyrics, bytes(art), mime)
            name = mp3.file_name(artist, title)
            same = key(name.removesuffix(".mp3"))
            raw = raws.get(raw_key or same)
            # 화면에서 이름을 고친 곡은 마지막으로 쓴 이름의 파일을 새 이름으로 옮긴다
            last = key(done_name.removesuffix(".mp3")) if done_name else same
            old = done.get(last) or done.get(same)
            target = where.done / name
            if old and unicodedata.normalize("NFC", old.name) != name:
                if key(old.stem) != same and target.exists():
                    yield Made(
                        name, "실패", [f"같은 이름의 파일이 이미 있습니다: {name}"]
                    )
                    continue
                old = old.rename(target)
            source = raw or old
            if source is None:
                yield Made(name, "실패", ["mp3가 없습니다"])
                continue
            try:
                same_sound = old is not None and (
                    raw is None or mp3.sound_size(raw) == mp3.sound_size(old)
                )
                if old and same_sound and not mp3.check(old, tags):
                    _remember(conn, track_id, done_name, name)
                    yield Made(name, "그대로")
                    continue
                target = old or target
                mp3.make(source, target, tags)
                _remember(conn, track_id, done_name, name)
                yield Made(name, "고침" if old else "만듦", mp3.notes(target))
            except mp3.BadMp3 as e:
                yield Made(name, "실패", [str(e)])


def _remember(
    conn: psycopg.Connection, track_id: int, was: str | None, name: str
) -> None:
    if was != name:
        conn.execute(
            "UPDATE track SET done_name = %s WHERE track_id = %s", (name, track_id)
        )


def strangers(conn: psycopg.Connection, where: Folders) -> list[str]:
    """완성 폴더에 있지만 DB에 없는 mp3. 이름을 바꾼 곡의 옛 파일이 여기 나온다."""
    known = {
        key(mp3.file_name(artist, title).removesuffix(".mp3"))
        for artist, title in conn.execute("SELECT artist, title FROM track").fetchall()
    }
    return sorted(p.name for k, p in _names(where.done).items() if k not in known)
