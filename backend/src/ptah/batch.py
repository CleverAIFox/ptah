"""곡 넣기 일곱 단계(ADR-0013). 한 번에 100곡까지.

1. 받기: 고른 파일의 경로, 크기, sha256을 적는다. 실패하면 멈춘다.
2. 검사: 짝, 길이, 빠진 것, 겹치는 것. 실패하면 아무것도 저장하지 않는다.
3. 처리: 가사 교정, 판정, mp3 완성. 실패하면 고쳐서 이어 한다.
4. 저장: mp3를 올려 확인한 뒤 한 트랜잭션으로 DB에 쓴다. 저장 규칙 넷(ADR-0014):
   - DB 저장 전에 실패하면 취소한다(올린 mp3 가운데 아무도 가리키지 않는 것을 치운다).
   - 저장됐는지 모르면(커밋 응답을 잃음) 실패로 단정하지 않고 DB에 묻는다.
     "이 곡들이 이 mp3_key로 지금 있나": 전부 있으면 백업으로, 하나도 없으면 다시 저장,
     일부만 있으면 멈춘다. 그동안 올린 mp3를 지우지 않는다.
   - DB 저장 뒤의 실패는 되돌리지 않고 이어 간다.
5. 백업: 허깅페이스에 복사한다. 실패하면 간격을 늘려 다시 한다.
6. 대조: 오라클과 허깅페이스에서 다시 받아 지문을 견준다. 다르면 알리고 지우지 않는다.
7. 삭제: 1단계 목록의 파일(sha256이 그대로인 것만), 그 `._` 짝, 비게 된 폴더를
   묻지 않고 지운다(휴지통이 아니다). 남은 것은 보인다. 되돌릴 수 없어 맨 끝에 한다.

진행 기록은 ``~/Library/Application Support/Ptah/jobs/추가-<때>.json``에, 중간 파일은
``~/Library/Caches/Ptah/work/추가-<때>/``에 둔다(`jobs`). 4단계를 마치면 중간 파일은
지운다. 5~7단계는 기록과 오라클·허깅페이스에서 받은 것만으로 돈다.
중간 파일이 날아갔으면 원본으로 다시 만든다.
올릴 mp3의 이름은 올리기 전에 기록에 적는다.
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import archive, backup, edits, jobs, mp3, resample
from . import space as capacity
from .finish import fingerprint
from .ingest import LENGTH_LIMIT_SEC, Plan, Planned, mp3_seconds
from .judge import Judge, undo
from .layout import space
from .library import Alias, EditRow, Full, Library, Mp3, NewSong, Refused
from .lyrics import normalize
from .objects import Objects, sha256_file
from .polish import Ask, NotPolished, polish
from .sound import known_fix

log = logging.getLogger("ptah.batch")

LIMIT = 100
KIND = "추가"
STEPS = ("받기", "검사", "처리", "저장", "백업", "대조", "삭제")
_RETRIES = 4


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
    art: str  # 넣은 그림. 보관함의 그림을 쓰면 빈 글일 수 있다
    lyrics: str  # 붙여 넣었거나 파일에서 읽은 원본. 없으면 빈 글(연주곡)
    art_album: int | None = None  # 보관함의 그림을 쓸 앨범(ADR-0015)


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
    converter: str = ""  # 48kHz로 맞췄으면 그 도구 판(resample.CONVERTER_ID)


@dataclass
class State:
    """묶음의 진행. 진행 기록(`jobs.Work.record`)에 둔다."""

    id: str
    kind: str = KIND
    step: int = 0  # 마친 단계
    inputs: list[Input] = field(default_factory=list)
    songs: list[Song] = field(default_factory=list)
    made: list[Made] = field(default_factory=list)
    track_ids: list[int] = field(default_factory=list)
    uploading: list[str] = field(default_factory=list)  # 올리기 전에 적은 mp3 이름
    upload_bytes: dict[str, int] = field(default_factory=dict)  # 그 크기(용량 셈)
    saving: bool = False  # DB에 쓰기 시작했다. 다시 켜면 먼저 DB에 묻는다
    folders: list[str] = field(default_factory=list)  # 고른 파일이 있던 폴더(1단계)
    left: list[str] = field(default_factory=list)  # 7단계에서 지우지 못한 것
    problems: list[str] = field(default_factory=list)
    aliases: list[dict[str, str]] = field(
        default_factory=list
    )  # 곡과 함께 적을 가수 답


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
    jobs_dir: Path | None = None  # None이면 jobs의 기본 자리
    work_dir: Path | None = None


def _sha(path: Path) -> str:
    return sha256_file(path)


def _write_state(work: jobs.Work, state: State) -> None:
    """적고 디스크에 내린 뒤에 돌아온다. 다음 단계는 그 뒤에 한다."""
    work.save(asdict(state))


def _read_state(work: jobs.Work) -> State:
    raw = work.load()
    raw["inputs"] = [Input(**i) for i in raw["inputs"]]
    raw["songs"] = [Song(**x) for x in raw["songs"]]
    raw["made"] = [Made(**m) for m in raw["made"]]
    raw.setdefault("aliases", [])
    return State(**raw)


def pending(tools_or_jobs: Path | None = None) -> list[str]:
    """끝나지 않은 묶음(아무도 잠그지 않은 기록). 앱이 켜질 때 이어 하거나 치운다."""
    return [i for i in jobs.unfinished(None, tools_or_jobs) if i.startswith(f"{KIND}-")]


def _chosen(song: Planned) -> list[Path]:
    paths = [p.path for p in (song.mp3, song.art, song.lyrics) if p and p.path]
    return [Path(p) for p in paths]


# ── 1. 받기
def take(
    plan: Plan, work: jobs.Work, tools: Tools, aliases: Sequence[Alias] = ()
) -> State:
    """고른 파일을 적는다. 읽지 못하면 멈춘다."""
    state = collect(plan, work.id, tools, aliases)
    _write_state(work, state)
    return state


def collect(plan: Plan, id: str, tools: Tools, aliases: Sequence[Alias] = ()) -> State:
    """1단계에서 적을 것(고른 파일의 경로, 크기, sha256과 곡). 아직 적지 않는다."""
    state = State(id, aliases=[asdict(a) for a in aliases])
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
    # 폴더 목록은 지금 적는다. 이어 할 때 이미 지운 파일의 폴더도 치우려고
    state.folders = folders_of([Path(i.path) for i in state.inputs])
    for song in plan.songs:
        e = song.entry
        art = str(song.art.path) if song.art and song.art.path else ""
        if e and song.mp3 and song.mp3.path and (art or song.art_album is not None):
            state.songs.append(
                Song(
                    song.key,
                    e.title,
                    e.artist,
                    e.album,
                    e.duration_ms,
                    e.source,
                    str(song.mp3.path),
                    art,
                    (song.lyrics.text if song.lyrics else "").replace("\x00", ""),
                    song.art_album,
                )
            )
    state.step = 1
    return state


def store(raw: dict[str, Any], tools: Tools) -> None:
    """적어 둔 1단계(`collect`)를 묶음의 진행 기록으로 쓴다.

    이어서 `resume`으로 한다.
    """
    work = jobs.Work(str(raw["id"]), tools.jobs_dir, tools.work_dir)
    work.save(raw)


# ── 2. 검사
def inspect(plan: Plan, tools: Tools) -> None:
    """하나라도 맞지 않으면 아무것도 저장하지 않고 멈춘다."""
    problems: list[str] = []
    if len(plan.songs) > LIMIT:
        problems.append(f"한 번에 {LIMIT}곡까지 추가해요({len(plan.songs)}곡)")
    names: dict[tuple[str, str], int] = {}
    for song in plan.songs:
        e = song.entry
        label = f"{e.artist} - {e.title}" if e else song.line
        if song.problems:
            problems += [f"{label}: {p}" for p in song.problems]
            continue
        has_art = bool(song.art and song.art.path) or song.art_album is not None
        if e is None or not (song.mp3 and song.mp3.path and has_art):
            problems.append(f"{label}: 노래, 곡 정보, 앨범아트 가운데 빠진 것이 있어요")
            continue
        try:
            seconds = mp3_seconds(Path(song.mp3.path))
        except Exception:  # noqa: BLE001 - 어떤 까닭이든 이 곡은 넣지 않는다
            problems.append(f"{label}: mp3를 읽지 못했어요")
            continue
        if abs(seconds - e.duration_ms / 1000) >= LENGTH_LIMIT_SEC:
            problems.append(f"{label}: 적은 길이와 mp3 길이가 1초 이상 달라요")
        if song.art_album is None and song.art and song.art.path:
            head = Path(song.art.path).read_bytes()[:8]
            if not (head.startswith(b"\xff\xd8\xff") or head == b"\x89PNG\r\n\x1a\n"):
                problems.append(f"{label}: 앨범아트가 JPEG나 PNG가 아니에요")
        key = (e.artist.lower(), e.title.lower())
        if key in names:
            problems.append(f"{label}: 이 묶음에 같은 곡이 두 번 있어요")
        names[key] = 1
    problems += count_before(plan)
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


def count_before(plan: Plan) -> list[str]:
    """저장 전에 센다: 곡 정보, 노래, 앨범아트, 가사(연주곡 제외)의 수와 짝.

    곡마다 노래와 가사가 하나씩이고(둘이 한 파일을 나눠 쓰지 않음), 짝이 없는 파일이
    없어야 한다. 앨범아트는 같은 앨범의 곡끼리 나눠 쓸 수 있다.
    """
    songs = plan.songs
    info = [s for s in songs if s.entry]
    mp3s = [s.mp3.id for s in songs if s.mp3]
    arts = [s for s in songs if s.art or s.art_album is not None]
    lyrics = [s for s in songs if s.lyrics and (s.lyrics.text or s.lyrics.path)]
    sung = [s for s in lyrics if s.lyrics and s.lyrics.text.strip()]
    out: list[str] = []
    n = len(songs)
    if not (len(info) == len(mp3s) == len(arts) == n):
        out.append(
            f"개수가 맞지 않아요: 곡 {n}, 곡 정보 {len(info)}, 노래 {len(mp3s)},"
            f" 앨범아트 {len(arts)}"
        )
    if len(set(mp3s)) != len(mp3s):
        out.append("노래 파일 하나를 두 곡이 함께 쓰고 있어요")
    texts = [s.lyrics.id for s in lyrics if s.lyrics]
    if len(set(texts)) != len(texts):
        out.append("가사 하나를 두 곡이 함께 쓰고 있어요")
    if len(lyrics) != n:
        out.append(f"가사가 빠진 곡이 있어요(곡 {n}, 가사 {len(lyrics)}, 연주곡 포함)")
    used = {p.id for s in songs for p in (s.mp3, s.art, s.lyrics) if p}
    loose = sorted(
        f.name
        for f in plan.files
        if f.kind in ("mp3", "art", "lyrics") and f.id not in used
    )
    if loose:
        out.append(f"짝이 없는 파일이 있어요: {', '.join(loose)}")
    log.info("저장 전 개수: 곡 %d, 가사 %d(연주곡 %d)", n, len(sung), n - len(sung))
    return out


def count_after(tools: Tools, state: State, got: backup.Restored) -> list[str]:
    """끝날 때 센다: 처음 곡 = 오라클의 곡 = 오라클의 mp3 = 백업의 곡 = 백업의 mp3."""
    keys = [str(m.mp3["key"]) for m in state.made]
    n = len(state.made)
    in_db = len(tools.lib.tracks_by_mp3(keys))
    listing = tools.objects.list()
    in_objects = sum(1 for k in keys if k in listing)
    in_backup = sum(1 for r in got.tables["track"] if r["mp3_key"] in set(keys))
    files = got.manifest["files"]
    in_backup_files = sum(1 for k in keys if k in files)
    counts = [n, in_db, in_objects, in_backup, in_backup_files]
    if len(set(counts)) == 1:
        return []
    return [
        f"개수가 맞지 않아요: 처음 {n}, 오라클의 곡 {in_db}, 오라클의 mp3 {in_objects},"
        f" 백업의 곡 {in_backup}, 백업의 mp3 {in_backup_files}"
    ]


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


def _art_of(e: Song, lib: Library) -> bytes:
    """넣을 그림. 보관함의 그림을 쓰기로 했으면 DB에서, 아니면 넣은 파일에서 읽는다."""
    if e.art_album is not None:
        found = lib.art(e.art_album)
        if found is None:
            raise BatchProblem(
                3, f"{e.artist} - {e.title}: 보관함의 그림을 찾지 못했어요"
            )
        return found[0]
    try:
        return Path(e.art).read_bytes()
    except OSError as err:
        raise BatchProblem(3, f"원본 앨범아트가 없어요: {e.art}") from err


def _finish_mp3(
    e: Song, text: str, folder: Path, art: bytes
) -> tuple[Path, Path, str, mp3.Tags]:
    """원본 mp3에 태그를 넣어 완성본을 작업 폴더에 만든다. 소리가 같은지 본다."""
    if not Path(e.mp3).exists():
        raise BatchProblem(3, f"원본 mp3가 없어요: {e.mp3}")
    art_sha = hashlib.sha256(art).hexdigest()
    art_file = folder / f"art-{art_sha}"
    if not art_file.exists():
        art_file.write_bytes(art)
    tags = mp3.Tags(e.title, e.artist, e.album, text, art, _mime(art))
    target = folder / f"{e.key}.mp3"
    try:
        source = resample.prepared(Path(e.mp3), folder)  # 48kHz면 원본 그대로
        ms = round(mp3_seconds(source) * 1000)
        if source != Path(e.mp3) and abs(ms - e.duration_ms) >= LENGTH_LIMIT_SEC * 1000:
            raise BatchProblem(
                3,
                f"{e.artist} - {e.title}: 48kHz로 맞추면 적은 길이와 1초 이상 달라져요",
            )
        mp3.make(source, target, tags)
    except mp3.BadMp3 as err:  # NotConverted도 여기로 온다
        raise BatchProblem(3, f"{e.artist} - {e.title}: {err}") from err
    if mp3.sound(target) != mp3.sound(source):
        raise BatchProblem(3, f"{e.artist} - {e.title}: 소리 데이터가 달라졌어요")
    return target, art_file, art_sha, tags


def process(work: jobs.Work, state: State, tools: Tools) -> State:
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
        target, art_file, art_sha, tags = _finish_mp3(
            e, text, work.folder, _art_of(e, tools.lib)
        )
        sound = mp3.sound(target)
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
                tags.mime,
                e.duration_ms,
                e.source,
                raw or None,
                text or None,
                tools.model if text else None,
                [asdict(x) for x in edits],
                asdict(finished),
                target.name,
                art_file.name,
                resample.CONVERTER_ID if resample.needs(Path(e.mp3)) else "",
            )
        )
        _write_state(work, state)  # 한 곡마다 남겨 이어 한다
    state.step = 3
    _write_state(work, state)
    return state


# ── 4. 저장
def _cancel(work: jobs.Work, state: State, tools: Tools) -> None:
    """DB 저장 전에 실패했다. 올린 mp3 가운데 아무도 가리키지 않는 것을 치운다."""
    if state.uploading:
        try:
            keep = edits.keep_keys(tools.lib, tools.jobs_dir, state.id)
            tools.objects.delete([k for k in state.uploading if k not in keep])
        except Exception as e:  # noqa: BLE001 - 못 치운 것은 고아 정리가 24시간 뒤 지운다
            log.warning("올린 mp3를 치우지 못함: %s", e)
    state.uploading = []
    state.saving = False
    _write_state(work, state)


def _ask(tools: Tools, made: list[Made]) -> list[int] | None:
    """이 곡들이 이 mp3 이름으로 지금 DB에 있나. 전부면 번호, 하나도 없으면 None.

    Raises:
        BatchProblem: 일부만 있다.
    """
    keys = [str(m.mp3["key"]) for m in made]
    found = tools.lib.tracks_by_mp3(keys)
    if len(found) == len(keys):
        return [found[k] for k in keys]
    if not found:
        return None
    raise BatchProblem(
        4,
        "일부 곡만 저장돼 멈췄어요. 원본 파일은 지우지 않았어요",
        [f"{m.artist} - {m.title}" for m in made if m.mp3["key"] in found],
    )


def _ensure_file(work: jobs.Work, state: State, m: Made, lib: Library) -> Path:
    """완성본이 작업 폴더에 없으면(날아감) 원본으로 다시 만든다. 이름이 같아야 한다."""
    target = work.folder / m.file
    art_file = work.folder / m.art_file
    if target.exists() and art_file.exists():
        return target
    song = next(e for e in state.songs if e.key == m.key)
    if any(
        jobs.unplugged(Path(i.path)) and not Path(i.path).exists() for i in state.inputs
    ):
        raise BatchProblem(4, jobs.PLUG_IN)  # 작업 폴더가 날아갔고 원본이 빠졌다
    target, _, _, _ = _finish_mp3(song, m.lyrics or "", work.folder, _art_of(song, lib))
    if _sha(target) != m.mp3["key"]:
        raise BatchProblem(4, f"{m.artist} - {m.title}: 다시 만든 mp3가 달라요")
    return target


def _songs(work: jobs.Work, state: State, lib: Library) -> list[NewSong]:
    out = []
    for m in state.made:
        _ensure_file(work, state, m, lib)
        out.append(
            NewSong(
                m.title,
                m.artist,
                m.album,
                (work.folder / m.art_file).read_bytes(),
                m.art_mime,
                m.duration_ms,
                m.source,
                m.lyrics_raw,
                m.lyrics,
                m.lyrics_made,
                Mp3(**m.mp3),
                [EditRow(**x) for x in m.edits],
            )
        )
    return out


def save(work: jobs.Work, state: State, tools: Tools) -> State:
    """mp3를 모두 올리고 확인한 뒤 한 트랜잭션으로 DB에 쓴다(저장 규칙 넷).

    "없다"는 답도 그 순간의 답이다. 결과를 모르는 시도가 한 번이라도 있었으면(이어
    하기 포함) 거절을 받았을 때 바로 취소하지 않고 한 번 더 묻는다(`_refused`).
    """
    unsure = state.saving  # 지난번 저장의 결과를 모른다: 먼저 DB에 묻는다
    if unsure and (ids := _asked(tools, state)) is not None:
        return _saved(work, state, ids)
    keys = [str(m.mp3["key"]) for m in state.made]
    try:
        sizes = {str(m.mp3["key"]): int(m.mp3["size"]) for m in state.made}
        capacity.room(tools.objects, sizes, tools.jobs_dir, work.id)  # 버킷의 실제 목록
        state.uploading = keys
        state.upload_bytes = sizes
        _write_state(work, state)  # 올리기 전에 이름과 크기를 적는다
        for i, m in enumerate(state.made, 1):
            tools.progress(
                4, STEPS[3], i - 1, len(state.made), f"{m.artist} - {m.title}"
            )
            path = _ensure_file(work, state, m, tools.lib)
            key = str(m.mp3["key"])
            jobs.retry(
                lambda key=key, path=path: tools.objects.put(key, path),
                sleep=tools.sleep,
                what="mp3 올리기",
            )
            # 올린 것을 앞 조금만 받아 크기와 자리를 본다(요청 하나)
            head = tools.objects.ranged(key, 0, 9)
            if (
                head.size != int(m.mp3["size"])
                or b"".join(head.body) != (path.read_bytes()[:10])
            ):
                raise BatchProblem(4, f"{m.artist} - {m.title}: 올린 mp3가 달라요")
        songs = _songs(work, state, tools.lib)
    except BatchProblem:
        _cancel(work, state, tools)
        raise
    except Full as e:
        _cancel(work, state, tools)
        raise BatchProblem(4, str(e)) from e
    except Refused as e:
        return _refused(work, state, tools, unsure, e)
    except Exception as e:
        _cancel(work, state, tools)
        raise BatchProblem(
            4, "저장하지 못해 이 묶음을 취소했어요. 다시 해 주세요"
        ) from e
    state.saving = True
    _write_state(work, state)  # 커밋 전에 적는다. 다시 켜면 먼저 묻는다
    for attempt in range(_RETRIES):
        try:
            aliases = [Alias(**a) for a in state.aliases]
            return _saved(work, state, tools.lib.add(songs, aliases))
        except Refused as e:  # 규칙 위반: 처음 시도면 커밋되지 않았다
            return _refused(work, state, tools, unsure, e)
        except Exception as e:  # 커밋됐는지 모른다
            unsure = True
            log.warning("저장 결과를 모름(%d/%d): %s", attempt + 1, _RETRIES, e)
            if (ids := _asked(tools, state)) is not None:
                return _saved(work, state, ids)
            tools.sleep(min(30.0, 2.0**attempt))  # 하나도 없다: 다시 저장한다
    raise BatchProblem(4, "저장하지 못했어요. 원본은 그대로예요. 다시 해 주세요")


_UNKNOWN = "저장됐는지 아직 몰라요. 연결되면 다시 확인해요. 원본은 그대로예요"


def _asked(tools: Tools, state: State) -> list[int] | None:
    """DB에 묻는다. 묻지 못하면 "아직 몰라요"로 두고 기록을 남긴다(취소하지 않는다)."""
    try:
        return jobs.retry(
            lambda: _ask(tools, state.made),
            sleep=tools.sleep,
            final=(BatchProblem,),
            what="저장 확인",
        )
    except BatchProblem:
        raise
    except Exception as e:
        raise BatchProblem(4, _UNKNOWN) from e


def _refused(
    work: jobs.Work, state: State, tools: Tools, unsure: bool, e: Refused
) -> State:
    """거절. 앞의 시도 결과를 몰랐으면 한 번 더 묻는다(뒤늦게 도착한 커밋)."""
    if unsure and (ids := _asked(tools, state)) is not None:
        return _saved(work, state, ids)
    _cancel(work, state, tools)
    raise BatchProblem(4, str(e)) from e


def _saved(work: jobs.Work, state: State, ids: list[int]) -> State:
    state.track_ids = ids
    state.saving = False
    state.uploading = []
    state.step = 4
    _write_state(work, state)
    work.drop_files()  # 5~7단계는 중간 파일 없이 돈다
    return state


# ── 5. 백업
def back_up(work: jobs.Work, state: State, tools: Tools) -> State:
    """허깅페이스에 백업한다. 실패하면 간격을 늘리며 다시 한다."""
    tools.progress(5, STEPS[4], 0, 1, "")
    try:
        jobs.retry(
            lambda: archive.take(tools.lib, tools.objects, tools.bucket),
            attempts=_RETRIES,
            base=5.0,
            sleep=tools.sleep,
            what="백업",
        )
    except Exception as e:
        raise BatchProblem(
            5, "백업하지 못했어요. 곡은 저장됐고, 원본 파일은 지우지 않았어요"
        ) from e
    state.step = 5
    _write_state(work, state)
    return state


# ── 6. 대조
def compare(work: jobs.Work, state: State, tools: Tools) -> State:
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
        check = work.folder / f"check-{i}.mp3"
        problems += [
            f"{name}: {p}"
            for p in _fetched(
                tools.objects, got, str(m.mp3["key"]), check, m.mp3["sound"]
            )
        ]
    problems += count_after(tools, state, got)
    if problems:
        state.problems = problems
        _write_state(work, state)
        raise BatchProblem(6, "대조가 맞지 않아 원본 파일을 지우지 않았어요", problems)
    state.problems = []
    state.step = 6
    _write_state(work, state)
    work.drop_files()
    return state


def _fetched(
    objects: Objects, got: backup.Restored, key: str, check: Path, sound: str
) -> list[str]:
    """오라클과 백업에서 mp3를 다시 받아 소리 지문을 견준다."""
    problems: list[str] = []
    for where, fetch in (
        ("오라클", lambda: objects.get(key)),
        ("백업", lambda: got.file(key)),
    ):
        try:
            check.write_bytes(fetch())
            if mp3.sound(check) != sound:
                problems.append(f"{where}의 mp3 소리가 달라요")
        except Exception:  # noqa: BLE001 - 받지 못한 것도 다른 것이다
            problems.append(f"{where}에서 mp3를 받지 못했어요")
        finally:
            check.unlink(missing_ok=True)
    return problems


def check_one(
    objects: Objects, got: backup.Restored, row: dict[str, Any], check: Path, sound: str
) -> list[str]:
    """저장한 한 곡을 오라클과 백업에서 견준다(곡 추가와 mp3 바꾸기가 같이 쓴다)."""
    problems: list[str] = []
    saved = {r["track_id"]: r for r in got.tables["track"]}
    hf = saved.get(row["track_id"])
    keys = ("title", "artist", "lyrics", "mp3_key", "sound_sha256")
    if hf is None or any(hf[k] != row[k] for k in keys):
        problems.append("백업의 값이 달라요")
    return problems + _fetched(objects, got, str(row["mp3_key"]), check, sound)


# ── 7. 삭제
def _allowed(path: Path) -> bool:
    resolved = path.resolve()
    if resolved in {p.resolve() for p in _protected()}:  # 없는 폴더도 지킨다
        return False
    if os.path.ismount(resolved):  # 디스크의 맨 위(어디에 붙였든)
        return False
    return resolved.parent != Path("/Volumes")


def _forms(path: Path) -> list[Path]:
    """같은 이름의 유니코드 모양들(그대로, NFC, NFD, 이름만 NFC·NFD).

    맥의 exFAT은 목록에 이름을 NFD로 보이지만, 지우기는 저장된 모양으로만 된다.
    윈도에서 옮긴 한글 이름은 NFC로 저장돼 있다.
    """
    out: list[Path] = []
    for p in (
        path,
        Path(unicodedata.normalize("NFC", str(path))),
        Path(unicodedata.normalize("NFD", str(path))),
        path.with_name(unicodedata.normalize("NFC", path.name)),
        path.with_name(unicodedata.normalize("NFD", path.name)),
    ):
        if p not in out:
            out.append(p)
    return out


def _unlink(path: Path) -> None:
    for p in _forms(path):
        try:
            p.unlink()
            return
        except FileNotFoundError:
            continue
    if path.exists():
        raise FileNotFoundError(2, "이름의 모양이 달라 지우지 못했어요", str(path))


def _rmdir(path: Path) -> None:
    for p in _forms(path):
        try:
            p.rmdir()
            return
        except FileNotFoundError:
            continue
    if path.exists():
        raise FileNotFoundError(2, "이름의 모양이 달라 지우지 못했어요", str(path))


def _remove(path: Path) -> None:
    """원본 하나를 지운다(시험이 이 자리에서 프로세스를 끈다).

    이미 없으면 지운 것이다. exFAT에서는 파일을 지우면 맥이 ``._<파일>``을 함께 지운다.
    """
    _unlink(path)


def folders_of(paths: list[Path]) -> list[str]:
    """고른 파일이 있던 폴더와, 그 폴더들 사이의 폴더(가장 위의 고른 폴더 아래만).

    예: ``넣을 곡/list.txt``와 ``넣을 곡/노래/1집/a.mp3``를 골랐으면 ``노래``도 든다.
    가장 위의 고른 폴더보다 위로는 올라가지 않는다.
    """
    parents = {p.parent for p in paths}
    out = set(parents)
    for parent in parents:
        # 가장 가까운 위의 고른 폴더까지, 그 사이를 모두 넣는다
        between: list[Path] = []
        for up in parent.parents:
            if up in parents:
                out.update(between)
                break
            between.append(up)
    return sorted(str(p) for p in out)


# 고른 파일이 있던 폴더 안에서 지우는 찌꺼기(맥·윈도가 만든 것)
JUNK = frozenset({".DS_Store", "._.DS_Store", "Thumbs.db", "desktop.ini"})


def _junk(folder: Path) -> list[Path]:
    """폴더의 찌꺼기: JUNK와 짝이 사라진 ``._*``."""
    out: list[Path] = []
    for p in folder.iterdir():
        if not p.is_file():
            continue
        if p.name in JUNK or (
            p.name.startswith("._") and not (folder / p.name[2:]).exists()
        ):
            out.append(p)
    return out


def _sweep_folder(folder: Path, notes: list[str]) -> None:
    """찌꺼기를 지우고, 비었으면 폴더와 그 짝 ``._<폴더>``를 지운다.

    다른 파일이 하나라도 있으면 폴더는 둔다. 숨은 파일만 남았으면 알린다
    (Finder에서 보이지 않아 빈 폴더로 보인다).
    """
    if not folder.is_dir():
        pair = folder.with_name(f"._{folder.name}")
        if pair.is_file():  # 폴더는 지웠는데 짝을 지우기 전에 꺼졌다
            _remove(pair)
        return
    for p in _junk(folder):
        _remove(p)
    rest = sorted(p.name for p in folder.iterdir())
    if rest:
        if all(n.startswith(".") for n in rest):
            shown = [n for n in rest if not (n.startswith("._") and n[2:] in rest)]
            notes.append(
                f"{folder}: 숨은 파일이 남아 폴더를 두었어요({', '.join(shown)})"
            )
        return
    if not _allowed(folder):
        return
    _rmdir(folder)
    pair = folder.with_name(f"._{folder.name}")
    if pair.is_file():
        _remove(pair)


def clean(work: jobs.Work, state: State, tools: Tools) -> State:
    """1단계 목록의 파일과 짝, 그 폴더의 찌꺼기, 빈 폴더를 지운다. 휴지통에 넣지 않는다.

    바뀐 파일은 두고 알린다. 다 지운 뒤 다시 훑어, 목록의 것이 0개일 때만 끝낸다.
    지우지 못한 것이 남으면 이름과 까닭을 보이고 기록을 두어 다음에 켤 때 다시 한다.
    """
    kept: list[str] = []  # 알릴 것: 고른 뒤 바뀐 파일, 숨은 파일만 남은 폴더
    left: list[str] = []
    changed: set[str] = set()
    for i, item in enumerate(state.inputs, 1):
        path = Path(item.path)
        tools.progress(7, STEPS[6], i - 1, len(state.inputs), path.name)
        pair = path.with_name(f"._{path.name}")
        if not path.exists() and jobs.unplugged(path):
            left.append(f"{path.name}: {jobs.PLUG_IN}")  # 기록을 두고 꽂은 뒤 지운다
            continue
        try:
            if path.exists():
                if path.stat().st_size != item.size or _sha(path) != item.sha256:
                    kept.append(f"{path}: 고른 뒤 바뀌어 두었어요")
                    changed.add(item.path)
                    continue
                _remove(path)
            # 지우다 꺼졌다 켜지면 파일은 이미 없다. 짝과 폴더는 그래도 치운다
            if pair.is_file():
                _remove(pair)
        except OSError as e:
            left.append(f"{path}: 지우지 못했어요({e.strerror})")
    folders = state.folders or sorted({str(Path(i.path).parent) for i in state.inputs})
    for last in (False, True):  # 지우는 동안 Finder가 .DS_Store를 다시 만들 수 있다
        deepest = sorted(map(Path, folders), key=lambda p: len(p.parts), reverse=True)
        for folder in deepest:
            try:
                _sweep_folder(folder, kept if last else [])
            except OSError as e:
                if last:
                    left.append(f"{folder}: 폴더를 지우지 못했어요({e.strerror})")
    # 다시 훑기: 목록의 것(바뀐 파일은 빼고)과 그 짝이 하나도 없어야 끝이다
    for item in state.inputs:
        path = Path(item.path)
        if item.path in changed:
            continue
        for p in (path, path.with_name(f"._{path.name}")):
            if any(str(p) in m for m in left):
                break  # 이미 까닭을 적었다
            if p.exists():
                left.append(f"{p}: 지웠는데 아직 있어요")
                break  # 파일이 남았으면 그 짝은 일부러 둔다
    state.left = kept + left
    if left:  # 다음에 켤 때 다시 한다
        _write_state(work, state)
        return state
    state.step = 7
    work.finish()
    return state


@contextmanager
def _timed(step: int, songs: int) -> Iterator[None]:
    """단계마다 걸린 초와 곡 수를 기록(ptah.log)에 남긴다. 곡 이름은 적지 않는다."""
    started = time.monotonic()
    try:
        yield
    finally:
        log.info(
            "노래 추가 %d단계(%s): %.1f초, 곡 %d",
            step,
            STEPS[step - 1],
            time.monotonic() - started,
            songs,
        )


def run(
    plan: Plan, tools: Tools, id: str | None = None, aliases: Sequence[Alias] = ()
) -> State:
    """일곱 단계를 차례로 한다. 멈추면 BatchProblem에 단계와 까닭이 있다.

    `id`를 주면 그 이름으로 기록한다(함께 넣기가 먼저 정해 둔다). `aliases`는 곡과
    같은 트랜잭션에 적을 가수 답이다.
    """
    work = jobs.Work(id or jobs.new_id(KIND), tools.jobs_dir, tools.work_dir).lock()
    try:
        try:
            with _timed(1, len(plan.songs)):
                state = take(plan, work, tools, aliases)
            with _timed(2, len(plan.songs)):
                inspect(plan, tools)
        except BatchProblem:
            work.finish()  # 저장한 것이 없다
            raise
        return _go(work, state, tools)
    finally:
        work.release()


def resume(id: str, tools: Tools) -> State:
    """마친 단계 다음부터 한다. 다른 프로세스가 잡고 있으면 jobs.Busy."""
    work = jobs.Work(id, tools.jobs_dir, tools.work_dir).lock()
    try:
        return _go(work, _read_state(work), tools)
    finally:
        work.release()


def _stale(work: jobs.Work, state: State) -> State:
    """저장 전인데 48kHz 도구 판이 바뀌었으면 그 곡은 원본에서 다시 만든다."""
    if state.step >= 4 or state.saving:
        return state  # 저장했거나 저장됐을 수 있다: 만든 것을 그대로 쓴다
    old = [
        m for m in state.made if m.converter and m.converter != resample.CONVERTER_ID
    ]
    if old:
        for m in old:
            (work.folder / m.file).unlink(missing_ok=True)
        state.made = [m for m in state.made if m not in old]
        state.step = min(state.step, 2)
        _write_state(work, state)
    return state


def _go(work: jobs.Work, state: State, tools: Tools) -> State:
    state = _stale(work, state)
    if state.step < 3:
        changed = [
            i.path
            for i in state.inputs
            if not Path(i.path).exists() or _sha(Path(i.path)) != i.sha256
        ]
        if changed and all(jobs.unplugged(Path(p)) for p in changed):
            raise BatchProblem(3, jobs.PLUG_IN, changed)  # 기록을 둔다
        if changed:
            raise BatchProblem(
                3, "고른 뒤 바뀌었거나 없어진 파일이 있어요. 다시 골라 주세요", changed
            )
        with _timed(3, len(state.songs)):
            state = process(work, state, tools)
    if state.step < 4:
        with _timed(4, len(state.songs)):
            state = save(work, state, tools)
    if state.step < 5:
        with _timed(5, len(state.songs)):
            state = back_up(work, state, tools)
    if state.step < 6:
        with _timed(6, len(state.songs)):
            state = compare(work, state, tools)
    with _timed(7, len(state.songs)):
        return clean(work, state, tools)


def abandon(id: str, tools: Tools) -> None:
    """저장 전에 멈춘 묶음을 치운다. 올린 mp3도 치운다. 저장했거나 모르면 남긴다."""
    work = jobs.Work(id, tools.jobs_dir, tools.work_dir).lock()
    try:
        try:
            state = _read_state(work)
        except OSError, ValueError, TypeError:
            work.finish()
            return
        if state.step >= 4 or state.saving:
            raise BatchProblem(state.step, "저장한 묶음은 계속해야 해요")
        _cancel(work, state, tools)
        work.finish()
    finally:
        work.release()


def load(id: str, jobs_dir: Path | None = None) -> State:
    """기록된 진행."""
    return _read_state(jobs.Work(id, jobs_dir))
