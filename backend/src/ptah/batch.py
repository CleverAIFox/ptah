"""곡 넣기 일곱 단계(ADR-0013). 한 번에 100곡까지.

1. 받기: 고른 파일의 경로, 크기, sha256을 적는다. 실패하면 멈춘다.
2. 검사: 짝, 길이, 빠진 것, 겹치는 것. 실패하면 아무것도 저장하지 않는다.
3. 처리: 가사 교정, 판정, mp3 완성. 실패하면 고쳐서 이어 한다.
4. 저장: mp3를 올려 확인한 뒤 DB에 쓴다. 실패하면 이 묶음을 취소하고 올린 mp3를 치운다.
5. 백업: 허깅페이스에 복사한다. 실패하면 다시 한다.
6. 대조: 오라클과 허깅페이스에서 다시 받아 지문을 견준다. 다르면 알리고 지우지 않는다.
7. 삭제: 1단계 목록의 파일(sha256이 그대로인 것만), 그 `._` 짝, 비게 된 폴더,
   작업 폴더를 묻지 않고 지운다(휴지통이 아니다). 남은 것은 보인다.

중간 파일은 ``~/Library/Caches/Ptah/work/<묶음>/``에만 둔다.
다시 켜면 이어 하거나 치운다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import archive, backup, mp3
from .finish import fingerprint
from .ingest import LENGTH_LIMIT_SEC, Plan, Planned, mp3_seconds
from .judge import Judge, undo
from .layout import space
from .library import EditRow, Library, Mp3, NewSong, Refused
from .lyrics import normalize
from .objects import Objects, sha256_file
from .polish import Ask, NotPolished, polish
from .sound import known_fix

log = logging.getLogger("ptah.batch")

LIMIT = 100
WORK = Path.home() / "Library" / "Caches" / "Ptah" / "work"
STEPS = ("받기", "검사", "처리", "저장", "백업", "대조", "삭제")
_STATE = "state.json"
_RETRIES = 3


def _protected() -> set[Path]:
    home = Path.home()
    return {
        Path("/"),
        home,
        home / "Downloads",
        home / "Desktop",
        home / "Documents",
        Path("/Volumes"),
        Path("/Users"),
    }


type Progress = Callable[[int, str, int, int, str], None]  # 단계, 이름, 한 것, 전체, 글


def quiet(_step: int, _name: str, _done: int, _total: int, _text: str) -> None:
    """진행을 보이지 않는다."""


class BatchProblem(Exception):
    """이 단계에서 멈췄다. 문장은 화면에 그대로 보여도 된다."""

    def __init__(self, step: int, message: str, problems: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.step = step
        self.problems = list(problems)


@dataclass
class Input:
    """1단계에서 적은 파일 하나."""

    path: str
    size: int
    sha256: str


@dataclass
class Song:
    """넣을 곡 하나. 다시 켜도 이어 하도록 1단계에서 적는다."""

    key: str
    title: str
    artist: str
    album: str
    duration_ms: int
    source: str
    mp3: str
    art: str
    lyrics: str  # 붙여 넣었거나 파일에서 읽은 원본. 없으면 빈 글(연주곡)


@dataclass
class Made:
    """3단계에서 만든 곡 하나."""

    key: str
    title: str
    artist: str
    album: str
    art_sha256: str
    art_mime: str
    duration_ms: int
    source: str
    lyrics_raw: str | None
    lyrics: str | None
    lyrics_made: str | None
    edits: list[dict[str, Any]]
    mp3: dict[str, Any]  # Mp3를 dict로
    file: str  # 작업 폴더 안의 완성본 이름
    art_file: str


@dataclass
class State:
    """묶음의 진행. 작업 폴더의 state.json에 둔다."""

    id: str
    step: int = 0  # 마친 단계
    inputs: list[Input] = field(default_factory=list)
    songs: list[Song] = field(default_factory=list)
    made: list[Made] = field(default_factory=list)
    batch_id: int | None = None
    track_ids: list[int] = field(default_factory=list)
    uploaded: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)  # 7단계에서 지우지 못한 것
    problems: list[str] = field(default_factory=list)


@dataclass
class Tools:
    """묶음이 쓰는 것. 시험은 가짜를 넣는다."""

    lib: Library
    objects: Objects
    bucket: backup.Bucket
    ask: Ask
    judge: Judge
    model: str  # lyrics_made에 적을 판과 모델
    progress: Progress = quiet
    sleep: Callable[[float], None] = time.sleep


def _sha(path: Path) -> str:
    return sha256_file(path)


def _write_state(folder: Path, state: State) -> None:
    part = folder / f".{_STATE}.part"
    part.write_text(json.dumps(asdict(state), ensure_ascii=False))
    part.replace(folder / _STATE)


def _read_state(folder: Path) -> State:
    raw = json.loads((folder / _STATE).read_text())
    raw["inputs"] = [Input(**i) for i in raw["inputs"]]
    raw["songs"] = [Song(**x) for x in raw["songs"]]
    raw["made"] = [Made(**m) for m in raw["made"]]
    return State(**raw)


def new_id() -> str:
    """작업 폴더 이름. 곡 이름은 쓰지 않는다."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def pending(root: Path = WORK) -> list[Path]:
    """끝나지 않은 작업 폴더. 앱이 켜질 때 이어 하거나 치운다."""
    if not root.exists():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir())


def _chosen(song: Planned) -> list[Path]:
    paths = [p.path for p in (song.mp3, song.art, song.lyrics) if p and p.path]
    return [Path(p) for p in paths]


# ── 1. 받기
def take(plan: Plan, folder: Path, tools: Tools) -> State:
    """고른 파일을 적는다. 읽지 못하면 멈춘다."""
    state = State(folder.name)
    paths: list[Path] = []
    for song in plan.songs:
        paths += _chosen(song)
    paths += [Path(f.path) for f in plan.files if f.kind == "list" and f.path]
    seen: set[Path] = set()
    for i, path in enumerate(paths, 1):
        if path in seen:
            continue
        seen.add(path)
        tools.progress(1, STEPS[0], i, len(paths), path.name)
        try:
            state.inputs.append(Input(str(path), path.stat().st_size, _sha(path)))
        except OSError as e:
            raise BatchProblem(1, f"파일을 읽지 못했어요: {path.name}") from e
    for song in plan.songs:
        e = song.entry
        if e and song.mp3 and song.mp3.path and song.art and song.art.path:
            state.songs.append(
                Song(
                    song.key,
                    e.title,
                    e.artist,
                    e.album,
                    e.duration_ms,
                    e.source,
                    str(song.mp3.path),
                    str(song.art.path),
                    (song.lyrics.text if song.lyrics else "").replace("\x00", ""),
                )
            )
    state.step = 1
    _write_state(folder, state)
    return state


# ── 2. 검사
def inspect(plan: Plan, tools: Tools) -> None:
    """하나라도 맞지 않으면 아무것도 저장하지 않고 멈춘다."""
    problems: list[str] = []
    if len(plan.songs) > LIMIT:
        problems.append(f"한 번에 {LIMIT}곡까지 넣어요({len(plan.songs)}곡)")
    names: dict[tuple[str, str], int] = {}
    for song in plan.songs:
        e = song.entry
        label = f"{e.artist} - {e.title}" if e else song.line
        if song.problems:
            problems += [f"{label}: {p}" for p in song.problems]
            continue
        if e is None or not (song.mp3 and song.mp3.path and song.art and song.art.path):
            problems.append(f"{label}: 노래, 곡 정보, 앨범아트 가운데 빠진 것이 있어요")
            continue
        try:
            seconds = mp3_seconds(Path(song.mp3.path))
        except Exception:  # noqa: BLE001 - 어떤 까닭이든 이 곡은 넣지 않는다
            problems.append(f"{label}: mp3를 읽지 못했어요")
            continue
        if abs(seconds - e.duration_ms / 1000) >= LENGTH_LIMIT_SEC:
            problems.append(f"{label}: 적은 길이와 mp3 길이가 1초 이상 달라요")
        head = Path(song.art.path).read_bytes()[:8]
        if not (head.startswith(b"\xff\xd8\xff") or head == b"\x89PNG\r\n\x1a\n"):
            problems.append(f"{label}: 앨범아트가 JPEG나 PNG가 아니에요")
        key = (e.artist.lower(), e.title.lower())
        if key in names:
            problems.append(f"{label}: 이 묶음에 같은 곡이 두 번 있어요")
        names[key] = 1
    exists = tools.lib.exists(
        (s.entry.artist, s.entry.title) for s in plan.songs if s.entry
    )
    problems += [
        f"{a} - {t}: 같은 곡이 보관함에 이미 있어요" for a, t in sorted(exists)
    ]
    tools.progress(2, STEPS[1], len(plan.songs), len(plan.songs), "")
    if problems:
        raise BatchProblem(
            2, "맞지 않는 곡이 있어 아무것도 저장하지 않았어요", problems
        )


# ── 3. 처리
def _judge(text: str, edits: list[EditRow], judge: Judge, keep: list[str]) -> str:
    """판정자에게 물어 틀린 고침은 되돌린다. 판정을 edits에 적는다."""
    lines = text.split("\n")
    for i, e in enumerate(edits):
        if not e.applied or e.verdict is not None or e.line_no > len(lines):
            continue
        answer = judge(e.before, e.after, lines[e.line_no - 1])
        applied = True
        if answer == "틀림":
            old = undo(lines[e.line_no - 1], e.before, e.after)
            if old is None:
                answer = "모름"
            else:
                lines[e.line_no - 1] = space(old, keep)
                applied = False
        edits[i] = EditRow(e.line_no, e.before, e.after, applied, answer)
    return "\n".join(lines)


def _mime(data: bytes) -> str:
    return "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"


def process(folder: Path, state: State, tools: Tools) -> State:
    """곡마다 가사를 다듬고 판정한 뒤 완성본을 작업 폴더에 만든다. 한 곡은 이어 한다."""
    done = {m.key for m in state.made}
    keep = tools.lib.keep_words()
    for i, e in enumerate(state.songs, 1):
        tools.progress(3, STEPS[2], i - 1, len(state.songs), f"{e.artist} - {e.title}")
        if e.key in done:
            continue
        raw = e.lyrics
        text = normalize(raw)
        edits: list[EditRow] = []
        if text:
            try:
                result = polish(raw, tools.ask, keep)
            except NotPolished as err:
                raise BatchProblem(3, f"{e.artist} - {e.title}: {err}") from err
            edits = [
                EditRow(
                    x.line_no,
                    x.before,
                    x.after,
                    True,
                    "규칙" if known_fix(x.before, x.after) else None,
                )
                for x in result.edits
            ] + [EditRow(x.line_no, x.before, x.after, False) for x in result.rejected]
            text = _judge(result.text, edits, tools.judge, keep)
        art = Path(e.art).read_bytes()
        art_sha = hashlib.sha256(art).hexdigest()
        art_file = folder / f"art-{art_sha}"
        if not art_file.exists():
            art_file.write_bytes(art)
        mime = _mime(art)
        tags = mp3.Tags(e.title, e.artist, e.album, text, art, mime)
        target = folder / f"{e.key}.mp3"
        try:
            mp3.make(Path(e.mp3), target, tags)
        except mp3.BadMp3 as err:
            raise BatchProblem(3, f"{e.artist} - {e.title}: {err}") from err
        sound = mp3.sound(target)
        if sound != mp3.sound(Path(e.mp3)):
            raise BatchProblem(3, f"{e.artist} - {e.title}: 소리 데이터가 달라졌어요")
        finished = Mp3(
            _sha(target),
            target.stat().st_size,
            round(mp3_seconds(target) * 1000),
            fingerprint(tags, art_sha),
            sound,
        )
        state.made.append(
            Made(
                e.key,
                e.title,
                e.artist,
                e.album,
                art_sha,
                mime,
                e.duration_ms,
                e.source,
                raw or None,
                text or None,
                tools.model if text else None,
                [asdict(x) for x in edits],
                asdict(finished),
                target.name,
                art_file.name,
            )
        )
        _write_state(folder, state)  # 한 곡마다 남겨 이어 한다
    state.step = 3
    _write_state(folder, state)
    return state


# ── 4. 저장
def _cancel(state: State, tools: Tools) -> None:
    """올린 mp3 가운데 아무것도 가리키지 않는 것을 치운다."""
    if not state.uploaded:
        return
    keep = tools.lib.mp3_keys()
    tools.objects.delete([k for k in state.uploaded if k not in keep])
    state.uploaded = []


def save(folder: Path, state: State, tools: Tools) -> State:
    """mp3를 모두 올리고 확인한 뒤 한 트랜잭션으로 DB에 쓴다."""
    adding = sum(int(m.mp3["size"]) for m in state.made)
    try:
        tools.lib.room(adding)
        for i, m in enumerate(state.made, 1):
            tools.progress(
                4, STEPS[3], i - 1, len(state.made), f"{m.artist} - {m.title}"
            )
            key = str(m.mp3["key"])
            tools.objects.put(key, folder / m.file)
            state.uploaded.append(key)
            _write_state(folder, state)
            # 올린 것을 앞뒤 조금만 받아 크기와 자리를 본다(요청 하나)
            head = tools.objects.ranged(key, 0, 9)
            if (
                head.size != int(m.mp3["size"])
                or b"".join(head.body) != ((folder / m.file).read_bytes()[:10])
            ):
                raise BatchProblem(4, f"{m.artist} - {m.title}: 올린 mp3가 달라요")
        batch_id = tools.lib.start_batch()
        state.batch_id = batch_id
        songs = [
            NewSong(
                m.title,
                m.artist,
                m.album,
                (folder / m.art_file).read_bytes(),
                m.art_mime,
                m.duration_ms,
                m.source,
                m.lyrics_raw,
                m.lyrics,
                m.lyrics_made,
                Mp3(**m.mp3),
                [EditRow(**x) for x in m.edits],
            )
            for m in state.made
        ]
        state.track_ids = tools.lib.add(batch_id, songs)
        tools.lib.finish_batch(batch_id)
    except BatchProblem:
        _cancel(state, tools)
        _write_state(folder, state)
        raise
    except Refused as e:
        _cancel(state, tools)
        _write_state(folder, state)
        raise BatchProblem(4, str(e)) from e
    except Exception as e:
        _cancel(state, tools)
        _write_state(folder, state)
        raise BatchProblem(
            4, "저장하지 못해 이 묶음을 취소했어요. 다시 해 주세요"
        ) from e
    state.step = 4
    _write_state(folder, state)
    return state


# ── 5. 백업
def back_up(folder: Path, state: State, tools: Tools) -> State:
    """허깅페이스에 백업한다. 실패하면 조금 기다렸다 다시 한다."""
    for attempt in range(1, _RETRIES + 1):
        tools.progress(5, STEPS[4], attempt - 1, _RETRIES, "")
        try:
            archive.take(tools.lib, tools.objects, tools.bucket)
            break
        except Exception as e:
            log.warning("백업 실패(%d/%d): %s", attempt, _RETRIES, e)
            if attempt == _RETRIES:
                raise BatchProblem(
                    5, "백업하지 못했어요. 곡은 저장됐고, 원본 파일은 지우지 않았어요"
                ) from e
            tools.sleep(5 * attempt)
    state.step = 5
    _write_state(folder, state)
    return state


# ── 6. 대조
def compare(folder: Path, state: State, tools: Tools) -> State:
    """오라클과 허깅페이스에서 다시 받아 곡과 mp3의 지문을 견준다."""
    problems: list[str] = []
    got = backup.read(tools.bucket)
    saved = {r["track_id"]: r for r in got.tables["track"]}
    for i, (track_id, m) in enumerate(zip(state.track_ids, state.made, strict=True), 1):
        tools.progress(6, STEPS[5], i - 1, len(state.made), f"{m.artist} - {m.title}")
        name = f"{m.artist} - {m.title}"
        row = tools.lib.song(track_id)
        if row is None:
            problems.append(f"{name}: 오라클에 없어요")
            continue
        want = {
            "title": m.title,
            "artist": m.artist,
            "album": m.album,
            "lyrics": m.lyrics,
            "lyrics_raw": m.lyrics_raw,
            "mp3_key": m.mp3["key"],
            "sound_sha256": m.mp3["sound"],
            "art_sha256": m.art_sha256,
        }
        if wrong := [k for k, v in want.items() if row[k] != v]:
            problems.append(f"{name}: 오라클의 값이 달라요({', '.join(wrong)})")
        hf = saved.get(track_id)
        if hf is None or any(
            hf[k] != want[k]
            for k in ("title", "artist", "lyrics", "mp3_key", "sound_sha256")
        ):
            problems.append(f"{name}: 백업의 값이 달라요")
        work = folder / f"check-{track_id}.mp3"
        for where, fetch in (
            ("오라클", lambda key=str(m.mp3["key"]): tools.objects.get(key)),
            ("백업", lambda key=str(m.mp3["key"]): got.file(key)),
        ):
            try:
                work.write_bytes(fetch())
                if mp3.sound(work) != m.mp3["sound"]:
                    problems.append(f"{name}: {where}의 mp3 소리가 달라요")
            except Exception:  # noqa: BLE001 - 받지 못한 것도 다른 것이다
                problems.append(f"{name}: {where}에서 mp3를 받지 못했어요")
            finally:
                work.unlink(missing_ok=True)
    if problems:
        state.problems = problems
        _write_state(folder, state)
        raise BatchProblem(6, "대조가 맞지 않아 원본 파일을 지우지 않았어요", problems)
    state.step = 6
    _write_state(folder, state)
    return state


# ── 7. 삭제
def _allowed(path: Path) -> bool:
    resolved = path.resolve()
    if resolved in {p.resolve() for p in _protected()}:  # 없는 폴더도 지킨다
        return False
    return resolved.parent != Path("/Volumes")  # 디스크의 맨 위


def clean(folder: Path, state: State, tools: Tools) -> State:
    """1단계 목록의 파일을 지운다. 바뀐 파일은 두고 알린다. 휴지통에 넣지 않는다."""
    left: list[str] = []
    parents: set[Path] = set()
    for i, item in enumerate(state.inputs, 1):
        path = Path(item.path)
        tools.progress(7, STEPS[6], i - 1, len(state.inputs), path.name)
        try:
            if not path.exists():
                continue
            if path.stat().st_size != item.size or _sha(path) != item.sha256:
                left.append(f"{path}: 고른 뒤 바뀌어 두었어요")
                continue
            path.unlink()
            pair = path.with_name(f"._{path.name}")
            if pair.is_file():
                pair.unlink()
            parents.add(path.parent)
        except OSError as e:
            left.append(f"{path}: 지우지 못했어요({e.strerror})")
    for parent in sorted(parents, key=lambda p: len(p.parts), reverse=True):
        try:
            rest = [p for p in parent.iterdir() if p.name != ".DS_Store"]
            if rest or not _allowed(parent):
                continue
            (parent / ".DS_Store").unlink(missing_ok=True)
            parent.rmdir()
        except OSError as e:
            left.append(f"{parent}: 폴더를 지우지 못했어요({e.strerror})")
    state.left = left
    state.step = 7
    shutil.rmtree(folder, ignore_errors=True)
    if folder.exists():
        left.append(f"{folder}: 작업 폴더가 남았어요")
    return state


def run(plan: Plan, tools: Tools, root: Path = WORK) -> State:
    """일곱 단계를 차례로 한다. 멈추면 BatchProblem에 단계와 까닭이 있다."""
    folder = root / new_id()
    folder.mkdir(parents=True, mode=0o700)
    try:
        state = take(plan, folder, tools)
        inspect(plan, tools)
    except BatchProblem:
        shutil.rmtree(folder, ignore_errors=True)  # 저장한 것이 없다
        raise
    return resume(folder, state, tools)


def resume(folder: Path, state: State, tools: Tools) -> State:
    """마친 단계 다음부터 한다."""
    if state.step < 3:
        changed = [
            i.path
            for i in state.inputs
            if not Path(i.path).exists() or _sha(Path(i.path)) != i.sha256
        ]
        if changed:
            raise BatchProblem(
                3, "고른 뒤 바뀐 파일이 있어요. 다시 골라 주세요", changed
            )
        state = process(folder, state, tools)
    if state.step < 4:
        state = save(folder, state, tools)
    if state.step < 5:
        state = back_up(folder, state, tools)
    if state.step < 6:
        state = compare(folder, state, tools)
    return clean(folder, state, tools)


def abandon(folder: Path, tools: Tools) -> None:
    """저장 전에 멈춘 작업 폴더를 치운다. 올린 mp3도 치운다. 저장한 뒤면 남긴다."""
    try:
        state = _read_state(folder)
    except OSError, ValueError, TypeError:
        shutil.rmtree(folder, ignore_errors=True)
        return
    if state.step >= 4:
        raise BatchProblem(state.step, "저장한 묶음은 이어 해야 해요")
    _cancel(state, tools)
    shutil.rmtree(folder, ignore_errors=True)


def load(folder: Path) -> State:
    """작업 폴더의 진행."""
    return _read_state(folder)
