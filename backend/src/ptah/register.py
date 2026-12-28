"""짝지은 곡을 넣고, 아직 다듬지 않은 가사를 다듬는다.

원본은 Cloudflare에 있다(ADR-0011).

파일을 R2에 먼저 올리고, 확인된 뒤에 한 곡을 한 묶음으로 D1에 적는다. 묶음은 전부 되거나
전부 안 된다.
"""

import re
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from . import mp3
from .cloud import Store, step
from .ingest import (
    LENGTH_LIMIT_SEC,
    MISSING,
    NO_READ,
    Entry,
    Planned,
    Problem,
    mp3_seconds,
)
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


@dataclass(frozen=True)
class Done:
    """한 곡을 다듬은 결과. 못 다듬었으면 result가 없다."""

    name: str
    result: Polished | None
    why: str


@dataclass(frozen=True)
class Upload:
    """R2에 올린 한 곡의 파일."""

    art: str
    mp3: str
    mp3_ms: int
    sound: str


def upload(store: Store, art: Path, sound_file: Path, *, over: bool = False) -> Upload:
    """앨범아트와 mp3를 R2에 올린다. 이미 있는 파일은 다시 올리지 않는다.

    Raises:
        Problem: mp3를 읽을 수 없다.
        cloud.Over: 사용량이 한도를 넘는다.
    """
    ms = round(mp3_seconds(sound_file) * 1000)
    picture = put_art(store, art, over=over)
    found, fingerprint = put_mp3(store, sound_file, over=over)
    return Upload(picture, found, ms, fingerprint)


@contextmanager
def _reading() -> Iterator[None]:
    """고른 파일을 읽다 난 오류를 화면에 보일 까닭으로 바꾼다."""
    try:
        yield
    except PermissionError:
        raise Problem(NO_READ) from None
    except OSError:  # 인터넷 오류는 Store가 Offline으로 바꿔 여기 오지 않는다
        raise Problem(MISSING) from None


def put_art(store: Store, art: Path, *, over: bool = False) -> str:
    """앨범아트를 올리고 R2의 이름을 돌려준다."""
    with _reading():
        picture = store.put(art, over=over)
    if picture.mime not in ("image/jpeg", "image/png"):
        raise Problem("앨범아트가 JPEG나 PNG가 아니에요")
    return picture.key


def put_mp3(store: Store, sound_file: Path, *, over: bool = False) -> tuple[str, str]:
    """mp3를 올리고 R2의 이름과 소리 지문을 돌려준다."""
    with _reading():
        fingerprint = mp3.sound(sound_file)
        found = store.put(sound_file, over=over)
    if found.mime != "audio/mpeg":
        raise Problem("mp3가 아니에요")
    return found.key, fingerprint


def _values(e: Entry, raw: str, up: Upload) -> dict[str, object]:
    return {
        "title": e.title,
        "artist": e.artist,
        "album": e.album,
        "art_key": up.art,
        "duration_ms": e.duration_ms,
        "source": e.source,
        "raw": raw,
        "lyrics": normalize(raw),
        "mp3_key": up.mp3,
        "mp3_ms": up.mp3_ms,
        "sound": up.sound,
    }


def save(store: Store, song: Planned, *, over: bool = False) -> str:
    """짝이 다 맞은 한 곡을 넣고 새로 넣음, 고침, 그대로 중 하나를 돌려준다.

    가수와 곡명(대소문자 무시)이 같은 곡이 있으면 그 곡을 고친다.
    """
    e = song.entry
    if (
        e is None
        or song.problems
        or not (song.mp3 and song.mp3.path and song.art and song.art.path)
    ):
        raise Problem("짝이 다 맞지 않은 곡은 넣지 않아요")
    raw = (song.lyrics.text if song.lyrics else "").replace("\x00", "")
    up = upload(store, song.art.path, song.mp3.path, over=over)
    values = _values(e, raw, up)
    old = store.one("find_track", title=e.title, artist=e.artist)
    album = step("add_album", album=e.album, art_key=up.art)
    if old is None:
        store.run(album, step("add_track", **values))
        return "새로 넣음"
    done = store.run(
        album,
        step("change_track", **values, track_id=old["track_id"]),
        step("drop_orphan_albums"),
    )
    return "고침" if done[1].changes else "그대로"


def update(
    store: Store,
    track_id: int,
    *,
    title: str,
    artist: str,
    album: str,
    duration_ms: int,
    source: str,
    lyrics_raw: str,
    art: Path | None = None,
    new_mp3: Path | None = None,
    over: bool = False,
) -> str:
    """곡을 번호로 고친다. 고침이나 그대로를 돌려준다. 이름을 고쳐도 같은 곡이다.

    Raises:
        Problem: 없는 번호, 적은 길이와 mp3 길이가 1초 이상 다름.
    """
    row = store.one("song", track_id=track_id)
    if row is None:
        raise Problem(f"없는 곡이에요: {track_id}")
    art_key, mp3_key, ms, sound = (
        row["art_key"],
        row["mp3_key"],
        row["mp3_ms"],
        row["sound_sha256"],
    )
    if new_mp3 is not None:
        ms = round(mp3_seconds(new_mp3) * 1000)
    gap = abs(ms - duration_ms) / 1000
    if gap >= LENGTH_LIMIT_SEC:  # 올리기 전에 본다
        raise Problem(f"적은 길이와 mp3 길이가 {gap:.1f}초 달라요")
    if art is not None:
        art_key = put_art(store, art, over=over)
    if new_mp3 is not None:
        mp3_key, sound = put_mp3(store, new_mp3, over=over)
    e = Entry(title, artist, album, duration_ms, source)
    raw = lyrics_raw.replace("\x00", "")
    values = _values(e, raw, Upload(art_key, mp3_key, ms, sound))
    done = store.run(
        step("add_album", album=album, art_key=art_key),
        step("change_track", **values, track_id=track_id),
        step("drop_orphan_albums"),
    )
    return "고침" if done[1].changes else "그대로"


def unverified(store: Store) -> list[tuple[int, str]]:
    """아직 정답과 견주지 않은 곡의 번호와 노래 목록 모양의 한 줄."""
    return [
        (
            r["track_id"],
            f"{r['title']}/{r['artist']}//{r['album']}///"
            f"{r['seconds'] // 60}:{r['seconds'] % 60:02}////{r['source']}",
        )
        for r in store.rows("unverified")
    ]


def verify(store: Store, track_ids: list[int]) -> list[int]:
    """확인 도장을 찍는다. 없는 번호가 하나라도 있으면 아무것도 찍지 않는다."""
    wanted = sorted(set(track_ids))
    found = {r["track_id"] for r in store.rows("tracks_in", ids=wanted)}
    if missing := sorted(set(wanted) - found):
        return missing
    store.run(step("verify", ids=wanted))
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


def relayout_all(store: Store, model: str) -> int:
    """띄어쓰기, 줄, 막는 기준만 바뀐 곡을 모델 없이 다시 만든다. 다시 만든 곡 수.

    원본과 모델이 전에 낸 글자 고침으로 만든다. 판정자가 틀리다고 한 고침은 다시 쓰지
    않는다. 전에 막혔다가 지금 기준을 통과한 고침은 판정 전까지 mp3로 가지 않는다.
    분명히 틀린 표기를 고친 것만 판정 없이 간다(`_verdict`).
    """
    made = _made(model)
    rest = _LAYOUT.sub("", made)
    keep = [r["word"] for r in store.rows("keep_words")]
    done = 0
    for row in store.rows("relayout_rows", made=made):
        track_id, raw, old = row["track_id"], row["lyrics_raw"], row["lyrics_made"]
        if old is None or _LAYOUT.sub("", old) != rest:
            continue  # 글자 규칙이나 모델이 바뀌면 polish_all이 처음부터 한다
        edits = store.rows("edits_to_rebuild", track_id=track_id)
        result = rebuild(
            raw, [Edit(r["line_no"], r["before"], r["after"]) for r in edits], keep
        )
        guard = {"track_id": track_id, "made": made, "raw": raw}
        steps = [
            step(
                "save_lyrics", track_id=track_id, lyrics=result.text, made=made, raw=raw
            )
        ]
        placed: dict[tuple[str, str], list[int]] = {
            (e.before, e.after): [] for e in result.edits
        }
        for e in result.edits:
            placed[e.before, e.after].append(e.line_no)
        for r in edits:
            lines = placed.get((r["before"], r["after"]))
            if lines:  # 줄이 옮겨졌으면 줄 번호를 따라 고친다
                steps.append(
                    step(
                        "edit_placed_if_saved",
                        **guard,
                        edit_id=r["edit_id"],
                        line_no=lines.pop(0),
                        verdict=_verdict(Edit(0, r["before"], r["after"])),
                    )
                )
            else:  # 찾지 못했거나 막힌 고침은 적용하지 않은 것으로 둔다
                steps.append(
                    step("edit_dropped_if_saved", **guard, edit_id=r["edit_id"])
                )
        if store.run(*steps)[0].changes:
            done += 1
    return done


def polish_left(store: Store, model: str) -> int:
    """polish_all이 다듬을 곡 수. 화면이 "3/100"을 보이는 데 쓴다."""
    row = store.one("not_made_count", made=_made(model))
    return int(row["n"]) if row else 0


def polish_all(store: Store, ask: Ask, model: str) -> Iterator[Done]:
    """다듬지 않았거나 옛 기준으로 다듬은 곡을 한 곡씩 다듬어 저장한다.

    규칙, 지시문, 모델이 바뀌면 전체 곡이 대상이 된다. 늘 원본에서 다시 만든다.
    """
    made = _made(model)
    keep = [r["word"] for r in store.rows("keep_words")]
    for row in store.rows("not_made", made=made):
        track_id, raw = row["track_id"], row["lyrics_raw"]
        name = f"{row['artist']} - {row['title']}"
        try:
            result = polish(raw, ask, keep)
        except NotPolished as e:
            yield Done(name, None, str(e))
            continue
        # 그사이 원본이 바뀌었으면 저장하지 않는다(뒤 문장도 저장된 때만 돈다)
        guard = {"track_id": track_id, "made": made, "raw": raw}
        steps = [
            step(
                "save_lyrics", track_id=track_id, lyrics=result.text, made=made, raw=raw
            ),
            step("clear_edits_if_saved", **guard),
        ]
        for edits, applied in ((result.edits, True), (result.rejected, False)):
            for e in edits:
                steps.append(
                    step(
                        "add_edit_if_saved",
                        **guard,
                        line_no=e.line_no,
                        before=e.before,
                        after=e.after,
                        applied=1 if applied else 0,
                        verdict=_verdict(e) if applied else None,
                    )
                )
        if not store.run(*steps)[0].changes:
            continue
        yield Done(name, result, "")


def keep_word(store: Store, word: str) -> int:
    """이 말은 앞으로 이 모양 그대로 둔다(띄어쓰기도). 다시 다듬을 곡 수를 돌려준다."""
    # D1의 changes는 트리거가 고친 줄까지 세므로, 다듬지 않은 곡 수의 차이로 센다
    done = store.run(
        step("status"),
        step("drop_keep_like", word=word),
        step("add_keep", word=word),
        step("redo_for_word", word=word),
        step("status"),
    )
    return int(done[4].rows[0]["unpolished"]) - int(done[0].rows[0]["unpolished"])


@dataclass(frozen=True)
class Change:
    """여러 곡에서 똑같이 바뀐 말 하나."""

    before: str
    after: str
    songs: int
    where: str  # 바뀐 말이 있는 줄 하나
    unsure: bool = False  # 판정자가 모름이라고 한 말


def changes(store: Store) -> list[Change]:
    """바뀐 말을 모은다. 띄어쓰기와 글자를 함께 보고, 줄 나누기는 빼고 본다."""
    songs: defaultdict[tuple[str, str], set[int]] = defaultdict(set)
    where: dict[tuple[str, str], str] = {}
    for row in store.rows("all_lyrics"):
        track_id, raw, lyrics = row["track_id"], row["lyrics_raw"], row["lyrics"]
        a = normalize(raw).split()
        b = [(w, line) for line in lyrics.split("\n") for w in line.split()]
        diff = SequenceMatcher(None, a, [w for w, _ in b], False)
        for tag, i1, i2, j1, j2 in diff.get_opcodes():
            if tag != "equal":
                pair = " ".join(a[i1:i2]), " ".join(w for w, _ in b[j1:j2])
                songs[pair].add(track_id)
                where.setdefault(pair, b[min(j1, len(b) - 1)][1] if b else "")
    unsure = {(r["before"], r["after"]) for r in store.rows("unsure_pairs")}
    found = [
        Change(*pair, len(ids), where[pair], pair in unsure)
        for pair, ids in songs.items()
    ]
    return sorted(found, key=lambda c: (not c.unsure, -c.songs, c.before))
