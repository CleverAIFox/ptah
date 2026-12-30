"""새 곡 묶음과 mp3 바꾸기를 함께 돌린다(ADR-0015).

- 시작할 때 모든 일의 진행 기록을 먼저 남긴다: 묶음의 이름, 바꿀 곡마다의 일 이름과
  고른 파일(크기, sha256). 그다음 바꾸기를 하나씩, 그 뒤에 새 곡 묶음을 한다.
- 새 곡 묶음(`batch.run`)과 mp3 바꾸기(`edits.edit(new_mp3=...)`)는 따로 저장한다.
  하나가 실패해도 다른 하나는 끝까지 간다. 결과는 따로 남는다.
- 원본 지우기는 각자 자기 파일만 한다. 모두 끝나면 고른 파일이 있던 폴더를 다시 훑어
  찌꺼기와 빈 폴더를 지운다. 이번 일에서 뺀 파일은 지우지 않고 남은 파일로 알린다.
- 꺼졌다 켜지면(`resume`) 끝나지 않은 바꾸기를 잇고 폴더를 훑는다. 새 곡 묶음의 남은
  단계는 `batch.resume`이 잇는다. 묶음의 기록이 없으면 묶음의 mp3가 그대로 있는지로
  끝났는지 본다(끝난 묶음은 원본을 지웠다).

진행 기록은 ``jobs/함께-<때>.json``이다. 곡 이름은 일 이름에 쓰지 않는다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import batch, edits, jobs
from .classify import Swap
from .ingest import Plan
from .library import Alias, Change
from .objects import sha256_file

log = logging.getLogger("ptah.together")

KIND = "함께"
WAITING, STARTED, DONE, FAILED = "waiting", "started", "done", "failed"
KEPT = "이번에 넣지 않아 두었어요"

type Say = Callable[[int, int, str], None]  # 바꾸기 한 것, 전체, 글


@dataclass
class Part:
    """mp3 바꾸기 하나."""

    job: str  # edits의 일 이름(먼저 정해 둔다)
    track_id: int
    label: str
    path: str
    size: int
    sha256: str
    state: str = WAITING
    message: str = ""


@dataclass
class Record:
    """함께 넣기의 진행."""

    id: str
    batch: str | None = None  # 새 곡 묶음의 일 이름
    batch_state: str = DONE
    batch_message: str = ""
    batch_problems: list[str] = field(default_factory=list)
    batch_inputs: list[list[Any]] = field(default_factory=list)  # [경로, sha256]
    batch_start: dict[str, Any] | None = None  # 묶음의 1단계(꺼져도 다시 만든다)
    songs: int = 0  # 추가한 곡 수
    parts: list[Part] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)  # 뺀 파일(지우지 않는다)
    left: list[str] = field(default_factory=list)  # 끝에 알릴 것

    def finished(self) -> bool:
        """모든 일이 끝났다(됐거나 실패했다)."""
        states = [self.batch_state, *(p.state for p in self.parts)]
        return all(s in (DONE, FAILED) for s in states)


def _save(work: jobs.Work, record: Record) -> None:
    work.save({"kind": KIND, **asdict(record)})


def _load(work: jobs.Work) -> Record:
    raw = work.load()
    raw.pop("kind", None)
    raw["parts"] = [Part(**p) for p in raw["parts"]]
    return Record(**raw)


def pending(jobs_dir: Path | None = None) -> list[str]:
    """끝나지 않은 함께 넣기."""
    return [i for i in jobs.unfinished(None, jobs_dir) if i.startswith(f"{KIND}-")]


def _new_ids(kind: str, n: int, taken: set[str]) -> list[str]:
    out: list[str] = []
    while len(out) < n:
        i = jobs.new_id(kind)
        if i not in taken:
            taken.add(i)
            out.append(i)
    return out


def _where(tools: batch.Tools) -> edits.Where:
    return edits.Where(tools.jobs_dir, tools.work_dir, tools.sleep)


def run(
    plan: Plan | None,
    swaps: Sequence[Swap],
    tools: batch.Tools,
    aliases: Sequence[Alias] = (),
    kept: Sequence[Path] = (),
    say: Say = lambda _d, _t, _x: None,
) -> Record:
    """새 곡 묶음과 mp3 바꾸기를 한다. 결과를 일마다 돌려준다.

    새 곡 묶음이 일시정지(`KeyboardInterrupt`)로 멈추면 기록을 남기고 그대로 던진다.
    """
    work = jobs.Work(jobs.new_id(KIND), tools.jobs_dir, tools.work_dir).lock()
    try:
        taken = {work.id}
        record = Record(work.id)
        if plan is not None and plan.songs:
            (record.batch,) = _new_ids(batch.KIND, 1, taken)
            try:  # 1·2단계(받기, 검사): 밖에 쓰기 전에 한다
                with batch._timed(1, len(plan.songs)):
                    start = batch.collect(plan, record.batch, tools, aliases)
                with batch._timed(2, len(plan.songs)):
                    batch.inspect(plan, tools)
                record.batch_start = asdict(start)
                record.batch_state = WAITING
                record.batch_inputs = [
                    [str(s.mp3.path), _sha(Path(s.mp3.path))]
                    for s in plan.songs
                    if s.mp3 and s.mp3.path
                ]
            except batch.BatchProblem as e:  # 아무것도 저장하지 않았다
                record.batch_state = FAILED
                record.batch_message, record.batch_problems = str(e), e.problems
        for job, w in zip(_new_ids("수정", len(swaps), taken), swaps, strict=True):
            part = Part(job, w.track_id, w.label, str(w.path), 0, "")
            try:
                part.size, part.sha256 = w.path.stat().st_size, sha256_file(w.path)
            except OSError:
                part.state, part.message = FAILED, f"고른 mp3가 없어요: {w.path.name}"
            record.parts.append(part)
        paths = [Path(p) for p, _ in record.batch_inputs]
        if plan is not None:
            paths += [Path(f.path) for f in plan.files if f.path]
        paths += [Path(p.path) for p in record.parts] + list(kept)
        record.folders = batch.folders_of(paths)
        record.kept = [str(p) for p in kept]
        _save(work, record)  # 모든 일을 먼저 적는다. 그 뒤에 시작한다
        _store(work, record, tools)
        return _go(work, record, tools, say)
    finally:
        work.release()


def _store(work: jobs.Work, record: Record, tools: batch.Tools) -> None:
    """적어 둔 묶음의 1단계를 묶음의 진행 기록으로 쓴다."""
    if record.batch_state != WAITING or record.batch_start is None:
        return
    if not jobs.Work(str(record.batch), tools.jobs_dir).record.exists():
        batch.store(record.batch_start, tools)
    record.batch_state = STARTED
    _save(work, record)


def restore(tools: batch.Tools) -> None:
    """꺼지기 전에 묶음의 기록을 쓰지 못한 함께 넣기가 있으면 지금 쓴다.

    다시 켤 때 맨 먼저 부른다. 그래야 `batch.pending`이 그 묶음을 본다.
    """
    for id in pending(tools.jobs_dir):
        try:
            work = jobs.Work(id, tools.jobs_dir, tools.work_dir).lock()
        except jobs.Busy:
            continue
        try:
            _store(work, _load(work), tools)
        except (OSError, ValueError, TypeError) as e:
            log.warning("함께 넣기 기록을 읽지 못함: %s", type(e).__name__)
        finally:
            work.release()


def resume(id: str, tools: batch.Tools, say: Say = lambda _d, _t, _x: None) -> Record:
    """꺼진 뒤 남은 바꾸기를 잇고 폴더를 훑는다.

    다른 프로세스가 잡고 있으면 jobs.Busy.
    """
    work = jobs.Work(id, tools.jobs_dir, tools.work_dir).lock()
    try:
        record = _load(work)
        where = _where(tools)
        edits.recover(tools.lib, tools.objects, where, tools.bucket)
        for part in record.parts:
            if part.state in (DONE, FAILED):
                continue
            if jobs.Work(part.job, tools.jobs_dir).record.exists():
                continue  # 아직 잇지 못했다(연결 없음 등). 다음에 다시 한다
            if _picked_gone(part):
                part.state = DONE  # 바꾸기는 맨 끝에 고른 파일을 지운다
                continue
            part.state = WAITING  # 실패했거나 시작하기 전에 꺼졌다: 다시 한다
        _store(work, record, tools)
        if record.batch_state == STARTED and record.batch:
            if not jobs.Work(record.batch, tools.jobs_dir).record.exists():
                if any(_same(p, sha) for p, sha in record.batch_inputs):
                    record.batch_state = FAILED
                    record.batch_message = (
                        "새 곡을 추가하지 못했어요. 원본은 그대로예요"
                    )
                else:
                    record.batch_state = DONE  # 묶음은 끝에 원본을 지웠다
                    record.songs = record.songs or len(record.batch_inputs)
            else:
                record.batch_state = STARTED  # batch.resume이 잇는다
        _save(work, record)
        return _go(work, record, tools, say, run_batch=False)
    finally:
        work.release()


def _sha(path: Path) -> str:
    try:
        return sha256_file(path)
    except OSError:
        return ""


def _same(path: str, sha: str) -> bool:
    p = Path(path)
    return p.exists() and _sha(p) == sha


def _picked_gone(part: Part) -> bool:
    return not _same(part.path, part.sha256)


def _go(
    work: jobs.Work,
    record: Record,
    tools: batch.Tools,
    say: Say,
    run_batch: bool = True,
) -> Record:
    where = _where(tools)
    todo = [p for p in record.parts if p.state in (WAITING, STARTED)]
    for i, part in enumerate(todo, 1):
        say(i - 1, len(todo), part.label)
        part.state = STARTED
        _save(work, record)
        try:
            edits.edit(
                tools.lib,
                tools.objects,
                [part.track_id],
                Change(),
                where=where,
                new_mp3=Path(part.path),
                bucket=tools.bucket,
                job_id=part.job,
            )
            part.state, part.message = DONE, ""
        except Exception as e:  # noqa: BLE001 - 다른 일은 끝까지 간다
            log.warning("mp3 바꾸기 실패: %s", type(e).__name__)
            part.message = (
                str(e) if isinstance(e, edits.EditProblem) else "바꾸지 못했어요"
            )
            # 기록이 남았으면 저장됐을 수 있다: 다시 켤 때 잇는다
            alive = jobs.Work(part.job, tools.jobs_dir).record.exists()
            part.state = STARTED if alive else FAILED
        _save(work, record)
    if len(todo):
        say(len(todo), len(todo), "")
    if run_batch and record.batch_state == STARTED and record.batch:
        try:
            state = batch.resume(record.batch, tools)
            record.batch_state, record.songs = DONE, len(state.track_ids)
            record.left += state.left
        except batch.BatchProblem as e:
            record.batch_message, record.batch_problems = str(e), e.problems
            alive = jobs.Work(record.batch, tools.jobs_dir).record.exists()
            record.batch_state = STARTED if alive else FAILED
        except BaseException:
            _save(
                work, record
            )  # 일시정지나 연결 끊김: 기록을 두고 batch.resume이 잇는다
            raise
        _save(work, record)
    if not record.finished():
        return record
    notes: list[str] = []
    try:
        for folder in sorted(
            map(Path, record.folders), key=lambda p: len(p.parts), reverse=True
        ):
            batch._sweep_folder(folder, notes)
    except OSError as e:
        notes.append(f"폴더를 지우지 못했어요({e.strerror})")
    record.left += notes + [f"{p}: {KEPT}" for p in record.kept if Path(p).exists()]
    work.finish()
    return record


def summary(record: Record) -> tuple[str, list[dict[str, object]]]:
    """끝난 뒤 보일 한 줄과 일마다의 결과(새 곡, mp3 바꾸기)."""
    parts: list[dict[str, object]] = []
    words: list[str] = []
    if record.batch:
        ok = record.batch_state == DONE
        text = f"새 곡 {record.songs}곡을 추가했어요" if ok else record.batch_message
        parts.append(
            {
                "name": "새 곡",
                "ok": ok,
                "message": text,
                "problems": record.batch_problems,
            }
        )
        words.append(text)
    if record.parts:
        done = [p for p in record.parts if p.state == DONE]
        bad = [p for p in record.parts if p.state != DONE]
        text = f"mp3 {len(done)}개를 바꿨어요"
        if bad:
            text += f", {len(bad)}개는 바꾸지 못했어요"
        parts.append(
            {
                "name": "mp3 바꾸기",
                "ok": not bad,
                "message": text,
                "problems": [f"{p.label}: {p.message}" for p in bad],
            }
        )
        words.append(text)
    return " · ".join(words), parts


def problems(record: Record) -> list[str]:
    """화면에 보일 까닭들(새 곡 묶음과 바꾸지 못한 mp3)."""
    out = list(record.batch_problems) if record.batch_state != DONE else []
    return out + [f"{p.label}: {p.message}" for p in record.parts if p.state != DONE]
