"""짝지은 곡을 DB에 넣고, 아직 다듬지 않은 가사를 다듬는다."""

import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

import psycopg

from .inbox import Entry, Problem, Song, check_mp3, key
from .judge import JUDGE_VERSION
from .layout import LAYOUT_VERSION
from .lyrics import RULE_VERSION, normalize
from .polish import (
    CHECK_VERSION,
    POLISH_VERSION,
    Ask,
    Edit,
    NotPolished,
    Polished,
    polish,
    rebuild,
)
from .sound import known_fix

_FIND_ALBUM = """
SELECT album_id FROM album WHERE title = %(title)s AND art_sha256 = sha256(%(art)s)
"""

_ADD_ALBUM = """
INSERT INTO album (title, art) VALUES (%(title)s, %(art)s) RETURNING album_id
"""

_FIND_TRACK = """
SELECT track_id FROM track
WHERE lower(artist) = lower(%(artist)s) AND lower(title) = lower(%(title)s)
"""

_ADD_TRACK = """
INSERT INTO track
  (album_id, title, artist, duration_ms, source, lyrics_raw, lyrics, raw_key)
VALUES
  (%(album_id)s, %(title)s, %(artist)s, %(duration_ms)s, %(source)s,
   %(raw)s, %(lyrics)s, %(raw_key)s)
"""

# 화면에서 이름을 고친 곡. 처음 넣을 때의 mp3 이름으로 찾는다
_FIND_RENAMED = """
SELECT track_id FROM track WHERE raw_key = %s
"""

# 값이 하나도 바뀌지 않으면 건너뛴다
_CHANGE_TRACK = """
UPDATE track SET
  album_id = %(album_id)s, title = %(title)s, artist = %(artist)s,
  duration_ms = %(duration_ms)s, source = %(source)s, lyrics_raw = %(raw)s,
  lyrics = CASE WHEN lyrics_raw = %(raw)s THEN lyrics ELSE %(lyrics)s END,
  lyrics_made = CASE WHEN lyrics_raw = %(raw)s THEN lyrics_made END
WHERE track_id = %(track_id)s
  AND (album_id, title, artist, duration_ms, source, lyrics_raw) IS DISTINCT FROM
      (%(album_id)s, %(title)s, %(artist)s, %(duration_ms)s, %(source)s, %(raw)s)
"""

_ORPHANS = """
DELETE FROM album a
WHERE NOT EXISTS (SELECT 1 FROM track t WHERE t.album_id = a.album_id)
"""

_NOT_MADE = """
SELECT track_id, artist, title, lyrics_raw FROM track
WHERE verified_at IS NOT NULL AND lyrics_made IS DISTINCT FROM %s
ORDER BY track_id
"""

_EDIT = """
INSERT INTO lyrics_edit (track_id, line_no, before, after, applied, verdict)
VALUES (%s, %s, %s, %s, %s, %s)
"""

# 이 말이 들어간 곳을 고쳤던 곡을 다시 다듬게 한다
_REDO = """
UPDATE track SET lyrics_made = NULL WHERE track_id IN (
  SELECT track_id FROM lyrics_edit WHERE applied AND strpos(before, %(word)s) > 0
) OR (
  strpos(replace(lyrics, ' ', ''), replace(%(word)s, ' ', '')) > 0
  AND strpos(lyrics, %(word)s) = 0
)
"""


@dataclass(frozen=True)
class Done:
    """한 곡을 다듬은 결과. 못 다듬었으면 result가 없다."""

    name: str
    result: Polished | None
    why: str


def save(conn: psycopg.Connection, song: Song) -> str:
    """한 곡을 넣고 새로 넣음, 고침, 그대로 중 하나를 돌려준다.

    먼저 찾아보고 없을 때만 넣는다. ON CONFLICT로 넣으면 겹칠 때마다 번호가
    하나씩 버려진다. 쓰는 사람이 하나라 동시에 넣는 일은 없다.
    """
    e = song.entry
    raw = song.lyrics_raw.replace("\x00", "")
    names = {"title": e.title, "artist": e.artist}
    picture = {"title": e.album, "art": song.art}
    with conn.transaction():
        album = (
            conn.execute(_FIND_ALBUM, picture).fetchone()
            or conn.execute(_ADD_ALBUM, picture).fetchone()
        )
        assert album is not None
        values = {
            **names,
            "album_id": album[0],
            "duration_ms": e.duration_ms,
            "source": e.source,
            "raw": raw,
            "lyrics": normalize(raw),
        }
        old = conn.execute(_FIND_TRACK, names).fetchone()
        if old is None:
            raw_key = key(f"{e.artist}-{e.title}")
            if conn.execute(_FIND_RENAMED, (raw_key,)).fetchone():
                conn.execute(_ORPHANS)
                return "그대로"  # 화면에서 고친 값이 노래.txt보다 앞선다
            conn.execute(_ADD_TRACK, {**values, "raw_key": raw_key})
            return "새로 넣음"
        done = conn.execute(_CHANGE_TRACK, {**values, "track_id": old[0]})
        conn.execute(_ORPHANS)
    return "고침" if done.rowcount else "그대로"


def update(
    conn: psycopg.Connection,
    root: Path,
    track_id: int,
    *,
    title: str,
    artist: str,
    album: str,
    duration_ms: int,
    source: str,
    lyrics_raw: str,
    art: bytes,
    new_mp3: bool = False,
) -> str:
    """곡을 번호로 고친다. 고침이나 그대로를 돌려준다.

    이름을 고쳐도 같은 곡이다. mp3는 처음 넣을 때의 이름(raw_key)으로 찾아 길이를 본다.
    new_mp3면 새 이름의 mp3를 막 놓은 것이라 그 이름으로 바꿔 찾는다.

    Raises:
        Problem: 없는 번호, 길이가 1초 이상 다름, mp3가 없음.
    """
    row = conn.execute(
        "SELECT coalesce(raw_key, lower(artist || '-' || title)) FROM track"
        " WHERE track_id = %s",
        (track_id,),
    ).fetchone()
    if row is None:
        raise Problem(f"없는 곡입니다: {track_id}")
    raw_key = key(f"{artist}-{title}") if new_mp3 else key(row[0])
    e = Entry(0, title, artist, album, duration_ms, source)
    check_mp3(root, e, raw_key)
    if not art:
        raise Problem("앨범아트가 없습니다")
    raw = lyrics_raw.replace("\x00", "")
    picture = {"title": album, "art": art}
    with conn.transaction():
        found = (
            conn.execute(_FIND_ALBUM, picture).fetchone()
            or conn.execute(_ADD_ALBUM, picture).fetchone()
        )
        assert found is not None
        values = {
            "track_id": track_id,
            "album_id": found[0],
            "title": title,
            "artist": artist,
            "duration_ms": duration_ms,
            "source": source,
            "raw": raw,
            "lyrics": normalize(raw),
        }
        done = conn.execute(_CHANGE_TRACK, values)
        conn.execute(
            "UPDATE track SET raw_key = %s WHERE track_id = %s"
            " AND raw_key IS DISTINCT FROM %s",
            (raw_key, track_id, raw_key),
        )
        conn.execute(_ORPHANS)
    return "고침" if done.rowcount else "그대로"


def unverified(conn: psycopg.Connection) -> list[tuple[int, str]]:
    """아직 정답과 견주지 않은 곡의 번호와 `노래.txt` 모양의 한 줄."""
    rows = conn.execute(
        "SELECT track_id, t.title, artist, a.title, duration_ms / 1000, source"
        " FROM track t JOIN album a USING (album_id)"
        " WHERE verified_at IS NULL ORDER BY track_id"
    ).fetchall()
    return [
        (n, f"{t}/{who}//{album}///{s // 60}:{s % 60:02}////{source}")
        for n, t, who, album, s, source in rows
    ]


def verify(conn: psycopg.Connection, track_ids: list[int]) -> list[int]:
    """확인 도장을 찍는다. 없는 번호가 하나라도 있으면 아무것도 찍지 않는다."""
    rows = conn.execute(
        "SELECT track_id FROM track WHERE track_id = ANY(%s)", (track_ids,)
    ).fetchall()
    if missing := sorted(set(track_ids) - {n for (n,) in rows}):
        return missing
    conn.execute(
        "UPDATE track SET verified_at = now()"
        " WHERE track_id = ANY(%s) AND verified_at IS NULL",
        (track_ids,),
    )
    return []


def _made(model: str) -> str:
    versions = f"규칙{RULE_VERSION} 줄{LAYOUT_VERSION} 교정{POLISH_VERSION}"
    versions += f" 검사{CHECK_VERSION}"
    return f"{versions} 판정{JUDGE_VERSION} {model}"


# 모델 없이 다시 만들 수 있는 판. 검사 판이 없는 옛 기록도 같게 본다
_LAYOUT = re.compile(r" (?:줄|검사)\d+(?= )")


def _verdict(e: Edit) -> str | None:
    """분명히 틀린 표기를 고친 것은 판정자에게 묻지 않는다."""
    return "규칙" if known_fix(e.before, e.after) else None


def relayout_all(conn: psycopg.Connection, model: str) -> int:
    """띄어쓰기, 줄, 막는 기준만 바뀐 곡을 모델 없이 다시 만든다. 다시 만든 곡 수.

    원본과 모델이 전에 낸 글자 고침으로 만든다. 판정자가 틀리다고 한 고침은 다시 쓰지
    않는다. 전에 막혔다가 지금 기준을 통과한 고침은 판정 전까지 mp3로 가지 않는다.
    분명히 틀린 표기를 고친 것만 판정 없이 간다(`_verdict`).
    """
    made = _made(model)
    rest = _LAYOUT.sub(" ", made)
    keep = [w for (w,) in conn.execute("SELECT word FROM lyrics_keep").fetchall()]
    rows = conn.execute(
        "SELECT track_id, lyrics_raw, lyrics_made FROM track"
        " WHERE verified_at IS NOT NULL AND lyrics_made IS DISTINCT FROM %s"
        " ORDER BY track_id",
        (made,),
    ).fetchall()
    done = 0
    for track_id, raw, old in rows:
        if old is None or _LAYOUT.sub(" ", old) != rest:
            continue  # 글자 규칙이나 모델이 바뀌면 polish_all이 처음부터 한다
        edits = conn.execute(
            "SELECT ctid, line_no, before, after FROM lyrics_edit"
            " WHERE track_id = %s AND verdict IS DISTINCT FROM '틀림'"
            " ORDER BY line_no, ctid",
            (track_id,),
        ).fetchall()
        result = rebuild(raw, [Edit(n, b, a) for _, n, b, a in edits], keep)
        with conn.transaction():
            saved = conn.execute(
                "UPDATE track SET lyrics = %s, lyrics_made = %s"
                " WHERE track_id = %s AND lyrics_raw = %s",
                (result.text, made, track_id, raw),
            )
            if not saved.rowcount:
                continue
            placed = {(e.before, e.after): [] for e in result.edits}
            for e in result.edits:
                placed[e.before, e.after].append(e.line_no)
            for ctid, _, before, after in edits:
                lines = placed.get((before, after))
                if lines:  # 줄이 옮겨졌으면 줄 번호를 따라 고친다
                    conn.execute(
                        "UPDATE lyrics_edit SET line_no = %s, applied = true,"
                        " verdict = coalesce(verdict, %s) WHERE ctid = %s",
                        (lines.pop(0), _verdict(Edit(0, before, after)), ctid),
                    )
                else:  # 찾지 못했거나 막힌 고침은 적용하지 않은 것으로 둔다
                    conn.execute(
                        "UPDATE lyrics_edit SET applied = false WHERE ctid = %s",
                        (ctid,),
                    )
        done += 1
    return done


def polish_left(conn: psycopg.Connection, model: str) -> int:
    """polish_all이 다듬을 곡 수. 화면이 "3/100"을 보이는 데 쓴다."""
    row = conn.execute(
        f"SELECT count(*) FROM ({_NOT_MADE}) t", (_made(model),)
    ).fetchone()
    return row[0] if row else 0


def polish_all(conn: psycopg.Connection, ask: Ask, model: str) -> Iterator[Done]:
    """다듬지 않았거나 옛 기준으로 다듬은 곡을 한 곡씩 다듬어 저장한다.

    규칙, 지시문, 모델이 바뀌면 전체 곡이 대상이 된다. 늘 원본에서 다시 만든다.
    """
    made = _made(model)
    keep = [w for (w,) in conn.execute("SELECT word FROM lyrics_keep").fetchall()]
    for track_id, artist, title, raw in conn.execute(_NOT_MADE, (made,)).fetchall():
        name = f"{artist} - {title}"
        try:
            result = polish(raw, ask, keep)
        except NotPolished as e:
            yield Done(name, None, str(e))
            continue
        with conn.transaction():
            # 그사이 원본이 바뀌었으면 저장하지 않는다
            saved = conn.execute(
                "UPDATE track SET lyrics = %s, lyrics_made = %s"
                " WHERE track_id = %s AND lyrics_raw = %s",
                (result.text, made, track_id, raw),
            )
            if not saved.rowcount:
                continue
            conn.execute("DELETE FROM lyrics_edit WHERE track_id = %s", (track_id,))
            for edits, applied in ((result.edits, True), (result.rejected, False)):
                for e in edits:
                    verdict = _verdict(e) if applied else None
                    row = (track_id, e.line_no, e.before, e.after, applied, verdict)
                    conn.execute(_EDIT, row)
        yield Done(name, result, "")


def keep_word(conn: psycopg.Connection, word: str) -> int:
    """이 말은 앞으로 이 모양 그대로 둔다(띄어쓰기도). 다시 다듬을 곡 수를 돌려준다."""
    with conn.transaction():
        conn.execute(
            "DELETE FROM lyrics_keep"
            " WHERE replace(word, ' ', '') = replace(%s, ' ', '')",
            (word,),
        )
        conn.execute("INSERT INTO lyrics_keep VALUES (%s)", (word,))
        return conn.execute(_REDO, {"word": word}).rowcount


@dataclass(frozen=True)
class Change:
    """여러 곡에서 똑같이 바뀐 말 하나."""

    before: str
    after: str
    songs: int
    where: str  # 바뀐 말이 있는 줄 하나
    unsure: bool = False  # 판정자가 모름이라고 한 말


def changes(conn: psycopg.Connection) -> list[Change]:
    """바뀐 말을 모은다. 띄어쓰기와 글자를 함께 보고, 줄 나누기는 빼고 본다."""
    songs: defaultdict[tuple[str, str], set[int]] = defaultdict(set)
    where: dict[tuple[str, str], str] = {}
    rows = conn.execute(
        "SELECT track_id, lyrics_raw, lyrics FROM track ORDER BY track_id"
    )
    for track_id, raw, lyrics in rows.fetchall():
        a = normalize(raw).split()
        b = [(w, line) for line in lyrics.split("\n") for w in line.split()]
        diff = SequenceMatcher(None, a, [w for w, _ in b], False)
        for tag, i1, i2, j1, j2 in diff.get_opcodes():
            if tag != "equal":
                pair = " ".join(a[i1:i2]), " ".join(w for w, _ in b[j1:j2])
                songs[pair].add(track_id)
                where.setdefault(pair, b[min(j1, len(b) - 1)][1] if b else "")
    unsure = set(
        conn.execute(
            "SELECT before, after FROM lyrics_edit WHERE applied AND verdict = '모름'"
        ).fetchall()
    )
    found = [
        Change(*pair, len(ids), where[pair], pair in unsure)
        for pair, ids in songs.items()
    ]
    return sorted(found, key=lambda c: (not c.unsure, -c.songs, c.before))
