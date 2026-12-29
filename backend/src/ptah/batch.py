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
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import archive, backup, edits, jobs, mp3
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
    """묶음의 진행. 진행 기록(`jobs.Work.record`)에 둔다."""

    id: str
    kind: str = KIND
    step: int = 0  # 마친 단계
    inputs: list[Input] = field(default_factory=list)
    songs: list[Song] = field(default_factory=list)
    made: list[Made] = field(default_factory=list)
    track_ids: list[int] = field(default_factory=list)
    uploading: list[str] = field(default_factory=list)  # 올리기 전에 적은 mp3 이름
    saving: bool = False  # DB에 쓰기 시작했다. 다시 켜면 먼저 DB에 묻는다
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
    return State(**raw)


def pending(tools_or_jobs: Path | None = None) -> list[str]:
    """끝나지 않은 묶음(아무도 잠그지 않은 기록). 앱이 켜질 때 이어 하거나 치운다."""
    return [i for i in jobs.unfinished(None, tools_or_jobs) if i.startswith(f"{KIND}-")]


def _chosen(song: Planned) -> list[Path]:
    paths = [p.path for p in (song.mp3, song.art, song.lyrics) if p and p.path]
    return [Path(p) for p in paths]


# ── 1. 받기
def take(plan: Plan, work: jobs.Work, tools: Tools) -> State:
    """고른 파일을 적는다. 읽지 못하면 멈춘다."""
    state = State(work.id)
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
    _write_state(work, state)
    return state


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


def _finish_mp3(e: Song, text: str, folder: Path) -> tuple[Path, Path, str, mp3.Tags]:
    """원본 mp3에 태그를 넣어 완성본을 작업 폴더에 만든다. 소리가 같은지 본다."""
    try:
        art = Path(e.art).read_bytes()
    except OSError as err:
        raise BatchProblem(3, f"원본 앨범아트가 없어요: {e.art}") from err
    if not Path(e.mp3).exists():
        raise BatchProblem(3, f"원본 mp3가 없어요: {e.mp3}")
    art_sha = hashlib.sha256(art).hexdigest()
    art_file = folder / f"art-{art_sha}"
    if not art_file.exists():
        art_file.write_bytes(art)
    tags = mp3.Tags(e.title, e.artist, e.album, text, art, _mime(art))
    target = folder / f"{e.key}.mp3"
    try:
        mp3.make(Path(e.mp3), target, tags)
    except mp3.BadMp3 as err:
        raise BatchProblem(3, f"{e.artist} - {e.title}: {err}") from err
    if mp3.sound(target) != mp3.sound(Path(e.mp3)):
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
        target, art_file, art_sha, tags = _finish_mp3(e, text, work.folder)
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


def _ensure_file(work: jobs.Work, state: State, m: Made) -> Path:
    """완성본이 작업 폴더에 없으면(날아감) 원본으로 다시 만든다. 이름이 같아야 한다."""
    target = work.folder / m.file
    art_file = work.folder / m.art_file
    if target.exists() and art_file.exists():
        return target
    song = next(e for e in state.songs if e.key == m.key)
    target, _, _, _ = _finish_mp3(song, m.lyrics or "", work.folder)
    if _sha(target) != m.mp3["key"]:
        raise BatchProblem(4, f"{m.artist} - {m.title}: 다시 만든 mp3가 달라요")
    return target


def _songs(work: jobs.Work, state: State) -> list[NewSong]:
    out = []
    for m in state.made:
        _ensure_file(work, state, m)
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
    """mp3를 모두 올리고 확인한 뒤 한 트랜잭션으로 DB에 쓴다(저장 규칙 넷)."""
    if state.saving:  # 지난번 저장의 결과를 모른다: 먼저 DB에 묻는다
        try:
            ids = jobs.retry(
                lambda: _ask(tools, state.made),
                sleep=tools.sleep,
                final=(BatchProblem,),
                what="저장 확인",
            )
        except BatchProblem:
            raise
        except Exception as e:
            raise BatchProblem(
                4, "저장됐는지 아직 몰라요. 연결되면 다시 확인해요. 원본은 그대로예요"
            ) from e
        if ids is not None:
            return _saved(work, state, ids)
    keys = [str(m.mp3["key"]) for m in state.made]
    try:
        tools.lib.room(sum(int(m.mp3["size"]) for m in state.made))
        state.uploading = keys
        _write_state(work, state)  # 올리기 전에 이름을 적는다
        for i, m in enumerate(state.made, 1):
            tools.progress(
                4, STEPS[3], i - 1, len(state.made), f"{m.artist} - {m.title}"
            )
            path = _ensure_file(work, state, m)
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
        songs = _songs(work, state)
    except BatchProblem:
        _cancel(work, state, tools)
        raise
    except Refused as e:
        _cancel(work, state, tools)
        raise BatchProblem(4, str(e)) from e
    except Exception as e:
        _cancel(work, state, tools)
        raise BatchProblem(
            4, "저장하지 못해 이 묶음을 취소했어요. 다시 해 주세요"
        ) from e
    state.saving = True
    _write_state(work, state)  # 커밋 전에 적는다. 다시 켜면 먼저 묻는다
    for attempt in range(_RETRIES):
        try:
            return _saved(work, state, tools.lib.add(songs))
        except Refused as e:  # 규칙 위반: 커밋되지 않았다. 다시 하지 않는다
            _cancel(work, state, tools)
            raise BatchProblem(4, str(e)) from e
        except Exception as e:  # 커밋됐는지 모른다
            log.warning("저장 결과를 모름(%d/%d): %s", attempt + 1, _RETRIES, e)
            try:
                ids = jobs.retry(
                    lambda: _ask(tools, state.made),
                    sleep=tools.sleep,
                    final=(BatchProblem,),
                    what="저장 확인",
                )
            except BatchProblem:
                raise
            except Exception as asked:
                raise BatchProblem(
                    4,
                    "저장됐는지 아직 몰라요. 연결되면 다시 확인해요. 원본은 그대로예요",
                ) from asked
            if ids is not None:
                return _saved(work, state, ids)
            tools.sleep(min(30.0, 2.0**attempt))  # 하나도 없다: 다시 저장한다
    raise BatchProblem(4, "저장하지 못했어요. 원본은 그대로예요. 다시 해 주세요")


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
        for where, fetch in (
            ("오라클", lambda key=str(m.mp3["key"]): tools.objects.get(key)),
            ("백업", lambda key=str(m.mp3["key"]): got.file(key)),
        ):
            try:
                check.write_bytes(fetch())
                if mp3.sound(check) != m.mp3["sound"]:
                    problems.append(f"{name}: {where}의 mp3 소리가 달라요")
            except Exception:  # noqa: BLE001 - 받지 못한 것도 다른 것이다
                problems.append(f"{name}: {where}에서 mp3를 받지 못했어요")
            finally:
                check.unlink(missing_ok=True)
    if problems:
        state.problems = problems
        _write_state(work, state)
        raise BatchProblem(6, "대조가 맞지 않아 원본 파일을 지우지 않았어요", problems)
    state.problems = []
    state.step = 6
    _write_state(work, state)
    work.drop_files()
    return state


# ── 7. 삭제
def _allowed(path: Path) -> bool:
    resolved = path.resolve()
    if resolved in {p.resolve() for p in _protected()}:  # 없는 폴더도 지킨다
        return False
    return resolved.parent != Path("/Volumes")  # 디스크의 맨 위


def _remove(path: Path) -> None:
    """원본 하나를 지운다(시험이 이 자리에서 프로세스를 끈다)."""
    path.unlink()


def clean(work: jobs.Work, state: State, tools: Tools) -> State:
    """1단계 목록의 파일을 지운다. 바뀐 파일은 두고 알린다. 휴지통에 넣지 않는다."""
    left: list[str] = []
    parents: set[Path] = set()
    for i, item in enumerate(state.inputs, 1):
        path = Path(item.path)
        tools.progress(7, STEPS[6], i - 1, len(state.inputs), path.name)
        pair = path.with_name(f"._{path.name}")
        try:
            if path.exists():
                if path.stat().st_size != item.size or _sha(path) != item.sha256:
                    left.append(f"{path}: 고른 뒤 바뀌어 두었어요")
                    continue
                _remove(path)
            # 지우다 꺼졌다 켜지면 파일은 이미 없다. 짝과 폴더는 그래도 치운다
            if pair.is_file():
                _remove(pair)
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
    work.finish()
    return state


def run(plan: Plan, tools: Tools) -> State:
    """일곱 단계를 차례로 한다. 멈추면 BatchProblem에 단계와 까닭이 있다."""
    work = jobs.Work(jobs.new_id(KIND), tools.jobs_dir, tools.work_dir).lock()
    try:
        try:
            state = take(plan, work, tools)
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


def _go(work: jobs.Work, state: State, tools: Tools) -> State:
    if state.step < 3:
        changed = [
            i.path
            for i in state.inputs
            if not Path(i.path).exists() or _sha(Path(i.path)) != i.sha256
        ]
        if changed:
            raise BatchProblem(
                3, "고른 뒤 바뀌었거나 없어진 파일이 있어요. 다시 골라 주세요", changed
            )
        state = process(work, state, tools)
    if state.step < 4:
        state = save(work, state, tools)
    if state.step < 5:
        state = back_up(work, state, tools)
    if state.step < 6:
        state = compare(work, state, tools)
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
