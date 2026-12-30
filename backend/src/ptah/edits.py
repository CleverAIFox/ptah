"""곡을 고치고, 지우고, 되돌린다(ADR-0013, ADR-0014).

mp3는 DB의 산출물이므로 값이 바뀌면 다시 만든다.

저장 규칙 넷을 따른다.

1. DB 저장 전에 실패하면 취소한다. 새로 올린 mp3 가운데 아무도 안 가리키는 것을 치운다.
2. DB 저장 뒤의 실패(백업)는 되돌리지 않고 이어 간다.
3. 저장됐는지 모르면 실패로 단정하지 않는다. 미리 받아 기록에 적은 되돌리기 번호
   (`change_set_id`)가 DB에 있는지 묻는다. 그동안 올린 mp3를 지우지 않는다.
4. 되돌리기로 쓸모없어진 mp3는 DB에 되돌림이 적힌 뒤에만 지운다.

- 일마다 진행 기록(`jobs`)을 남긴다. 꺼졌다 켜지면 `recover`가 이어서 끝낸다.
  저장을 마친 일의 기록은 백업이 끝나면 지운다(`finish_saved`).
- 여러 곡을 고치면 mp3를 동시에 몇 곡씩 다시 만든다. 하나라도 실패하면 모두 취소한다.
- 태그 값이 그대로인 곡(길이, 출처만 바뀜)은 mp3를 다시 만들지 않는다.
- 되돌리기는 화면이 보낸 번호로 한다. 이미 되돌린 번호면 아무것도 하지 않는다.
- mp3 바꾸기(한 곡씩): 고른 새 mp3에 지금의 제목, 가사, 앨범아트를 넣어 완성본을
  만든다. 견줄 소리 지문은 새 파일의 것이다. 적힌 길이와 1초 이상 다르면 저장하지
  않는다. 소리가 지금과 같으면 바꿀 것이 없다고 알린다. 저장 뒤는 곡 추가와 같다:
  백업 → 대조 → 고른 파일 지우기. 꺼져도 이어 한다. 되돌리기 한 번에 함께 돌아간다.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from . import backup, jobs, mp3, resample, space
from .finish import fingerprint
from .ingest import mp3_seconds
from .library import Change, EditRow, Full, Library, Mp3, Refused, Undone
from .lyrics import normalize
from .objects import Objects, sha256_file

log = logging.getLogger("ptah.edits")

AT_ONCE = 3
LENGTH = "길이가 달라요. 다른 버전이면 길이와 가사를 확인해 주세요"
SAME_SOUND = "지금 mp3와 소리가 같아요. 바꿀 것이 없어요"
KINDS = ("수정", "삭제", "되돌리기")
UNKNOWN = "저장됐는지 아직 몰라요. 연결되면 다시 확인해요"


class EditProblem(Exception):
    """고치지 못했다. 아무것도 바뀌지 않았거나, 다시 켜면 이어서 끝낸다."""


@dataclass(frozen=True)
class Planned:
    """한 곡이 어떻게 바뀌는지. 저장하기 전에 화면에 보인다."""

    track_id: int
    field: str
    before: str
    after: str


@dataclass
class Where:
    """일이 쓰는 곳. 시험은 임시 폴더를 넣는다."""

    jobs_dir: Path | None = None  # None이면 jobs의 기본 자리
    work_dir: Path | None = None
    sleep: Callable[[float], None] = time.sleep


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


@dataclass
class _Made:
    mp3: Mp3
    path: Path | None  # 새로 올릴 파일. 그대로면 None


def _new_mp3(
    record: dict[str, Any], row: dict[str, Any], change: Change, folder: Path
) -> Path:
    """고른 새 mp3가 그대로 있고, 길이가 맞고, 소리가 다른지 본다.

    48kHz가 아니면 작업 폴더에 48kHz로 맞춘 것을 돌려준다. 길이와 「같은 소리」는
    맞춘 뒤의 것으로 판단한다. 고른 파일은 읽기만 한다.

    Raises:
        EditProblem: 없거나 바뀌었거나, 맞추지 못했거나, 길이가 1초 이상 다르거나,
            소리가 같다.
    """
    picked = record["mp3"]
    path = Path(picked["path"])
    name = path.name
    try:
        if (
            path.stat().st_size != picked["size"]
            or sha256_file(path) != picked["sha256"]
        ):
            raise EditProblem(f"고른 뒤 바뀐 mp3예요: {name}")
        path = resample.prepared(path, folder)
        seconds = mp3_seconds(path)
        new_sound = mp3.sound(path)
    except resample.NotConverted as e:
        raise EditProblem(f"{name}: {e}") from e
    except OSError as e:
        raise EditProblem(f"고른 mp3가 없어요: {name}") from e
    except Exception as e:  # noqa: BLE001 - 읽지 못하는 mp3
        if isinstance(e, EditProblem):
            raise
        raise EditProblem(f"mp3를 읽지 못했어요: {name}") from e
    if new_sound == row["sound_sha256"]:
        raise EditProblem(SAME_SOUND)
    want_ms = (
        change.duration_ms if change.duration_ms is not None else row["duration_ms"]
    )
    if abs(seconds * 1000 - int(want_ms)) >= 1000:
        raise EditProblem(LENGTH)
    picked["sound"] = new_sound
    return path


def _make(
    lib: Library,
    objects: Objects,
    folder: Path,
    row: dict[str, Any],
    change: Change,
    new_mp3: Path | None = None,
    new_sound: str | None = None,
) -> _Made:
    """새 태그로 완성본을 작업 폴더에 만든다. 올리지는 않는다.

    `new_mp3`가 있으면 그 파일의 소리로 만든다(mp3 바꾸기).
    """
    if change.art is not None:
        art, mime = change.art, str(change.art_mime)
    else:
        found = lib.art(int(row["album_id"]))
        if found is None:
            raise EditProblem("앨범아트를 찾지 못했어요")
        art, mime = found
    tags = _tags(row, change, art, mime)
    want = fingerprint(tags, hashlib.sha256(art).hexdigest())
    sound = new_sound or str(row["sound_sha256"])
    if new_mp3 is None and want == row["mp3_tags"]:
        same = Mp3(
            row["mp3_key"], row["mp3_bytes"], row["mp3_ms"], want, row["sound_sha256"]
        )
        return _Made(same, None)
    target = folder / f"{row['track_id']}.mp3"
    if new_mp3 is not None:
        source = new_mp3  # 고른 파일은 읽기만 한다
    else:
        source = folder / f"{row['track_id']}-source.mp3"
        objects.download(str(row["mp3_key"]), source)
    try:
        mp3.make(source, target, tags)  # 다시 읽어 태그를 견주고 소리가 같은지 본다
    except mp3.BadMp3 as e:
        raise EditProblem(f"{row['artist']} - {row['title']}: {e}") from e
    finally:
        if new_mp3 is None:
            source.unlink(missing_ok=True)
    if mp3.sound(target) != sound:
        raise EditProblem(f"{row['artist']} - {row['title']}: 소리 데이터가 달라요")
    key = sha256_file(target)
    ms = round(mp3_seconds(target) * 1000)
    return _Made(Mp3(key, target.stat().st_size, ms, want, sound), target)


# ── 진행 기록
def _change_json(change: Change, work: jobs.Work) -> dict[str, Any]:
    out = asdict(change)
    art = out.pop("art")
    if art is not None:  # 앨범아트는 기록 옆 파일에(날아가지 않는 곳)
        jobs.write_durable(work.side, art)
    out["has_art"] = art is not None
    return out


def _change_from(raw: dict[str, Any], work: jobs.Work) -> Change:
    raw = dict(raw)
    has_art = raw.pop("has_art")
    return Change(**raw, art=work.side.read_bytes() if has_art else None)


def _edits_json(edits: dict[int, Sequence[EditRow]] | None) -> dict[str, Any] | None:
    if edits is None:
        return None
    return {str(k): [asdict(e) for e in v] for k, v in edits.items()}


def _edits_from(raw: dict[str, Any] | None) -> dict[int, Sequence[EditRow]] | None:
    if raw is None:
        return None
    return {int(k): [EditRow(**e) for e in v] for k, v in raw.items()}


def keep_keys(lib: Library, jobs_dir: Path | None, mine: str = "") -> set[str]:
    """지우면 안 되는 mp3: DB와 되돌리기 기록이 가리키는 것, 저장 전인 일이 올린 것.

    기록을 먼저 읽고 DB를 읽는다. 그사이 저장한 일의 mp3는 DB 쪽에 든다.
    저장을 마친 일의 올린 목록은 지키지 않는다(DB가 가리키는 것만 남는다).
    """
    keep: set[str] = set()
    for other in jobs.records(jobs_dir):  # 지금 돌고 있는(잠긴) 일도
        if other == mine:
            continue
        try:
            raw = jobs.Work(other, jobs_dir).load()
        except OSError, ValueError:
            continue
        if not _saved_record(raw):
            keep |= set(raw.get("uploading", []))
        keep |= set(raw.get("candidates", []))
    return keep | lib.mp3_keys()


def _saved_record(raw: dict[str, Any]) -> bool:
    """DB 저장을 마친 기록인가(곡 추가는 4단계, 수정은 백업 단계부터)."""
    step = raw.get("step")
    if isinstance(step, int):
        return step >= 4  # 저장 결과를 모르는 동안(saving)은 3단계다
    return step in ("백업", "대조", "지우기")


def _drop(
    lib: Library, objects: Objects, where: Where, mine: str, keys: list[str]
) -> None:
    """아무도 가리키지 않는 mp3만 지운다. 못 지우면 고아 정리가 나중에 지운다."""
    if not keys:
        return
    try:
        keep = keep_keys(lib, where.jobs_dir, mine)
        objects.delete([k for k in keys if k not in keep])
    except Exception as e:  # noqa: BLE001
        log.warning("mp3를 치우지 못함: %s", e)


def _attempt(work: jobs.Work, record: dict[str, Any]) -> bool:
    """커밋을 시도한다고 기록에 적는다. 앞서 결과를 모르는 시도가 있었으면 참.

    다시 켜서 이어 할 때 기록에 남은 시도도 센다(그 커밋이 뒤늦게 도착할 수 있다).
    """
    before = bool(record.get("tried"))
    record["tried"] = True
    work.save(record)
    return before


def _ask(asked: Callable[[], bool], where: Where) -> bool:
    try:
        return jobs.retry(asked, sleep=where.sleep, what="저장 확인")
    except Exception as e:
        raise EditProblem(UNKNOWN) from e


def _commit(
    act: Callable[[], object],
    asked: Callable[[], bool],
    where: Where,
    attempts: int = 3,
    unsure: bool = False,
) -> None:
    """DB에 쓴다. 저장됐는지 모르면 먼저 묻고, 안 됐으면 다시 쓴다.

    "없다"는 답도 그 순간의 답이다. 앞의 커밋이 뒤늦게 도착하면 다시 쓴 것이 규칙에
    걸린다. 그래서 결과를 모르는 시도가 한 번이라도 있었으면(`unsure`, 이어 하기 포함)
    거절을 받았을 때 한 번 더 묻는다. 저장돼 있으면 성공이다.

    Raises:
        Refused: 규칙 위반. 커밋되지 않았다.
        EditProblem: 저장됐는지 끝내 모른다(기록은 남는다).
    """
    for n in range(attempts):
        try:
            act()
            return
        except Refused:
            if unsure and _ask(asked, where):
                return  # 앞의 커밋이 뒤늦게 도착했다
            raise
        except Exception as e:  # 커밋됐는지 모른다
            unsure = True
            log.warning("저장 결과를 모름(%d/%d): %s", n + 1, attempts, e)
            if _ask(asked, where):
                return
            where.sleep(min(30.0, 2.0**n))
    raise EditProblem(UNKNOWN)


def _saved(work: jobs.Work, record: dict[str, Any]) -> int:
    """저장을 마쳤다. 기록은 백업이 끝나면 지운다."""
    record["step"] = "백업"
    record["saved_at"] = time.time()
    work.save(record)
    work.side.unlink(missing_ok=True)
    work.drop_files()
    return int(record["change_set_id"])


# ── 수정
def edit(
    lib: Library,
    objects: Objects,
    track_ids: Sequence[int],
    change: Change,
    edits: dict[int, Sequence[EditRow]] | None = None,
    progress: Callable[[int, int], None] = lambda _d, _t: None,
    where: Where | None = None,
    new_mp3: Path | None = None,
    bucket: backup.Bucket | None = None,
    job_id: str | None = None,
) -> int:
    """여러 곡을 고치고 mp3를 다시 만든다. 되돌리기 번호를 돌려준다.

    `new_mp3`가 있으면 한 곡의 mp3를 그 파일로 바꾼다. 그때는 백업(`bucket`),
    대조, 고른 파일 지우기까지 한다. `job_id`를 주면 그 이름으로 기록한다
    (함께 넣기가 먼저 정해 둔다).

    Raises:
        EditProblem: 실패했다. 저장 전이면 아무것도 바뀌지 않았다.
    """
    where = where or Where()
    change = clean_change(change)
    ids = sorted(set(track_ids))
    if not ids:
        raise EditProblem("고를 곡이 없어요")
    if new_mp3 is not None and (len(ids) != 1 or bucket is None):
        raise EditProblem("mp3는 한 곡씩 바꿔요")
    work = jobs.Work(job_id or jobs.new_id("수정"), where.jobs_dir, where.work_dir)
    work.lock()
    try:
        record: dict[str, Any] = {
            "kind": "수정",
            "change_set_id": lib.new_change_set_id(),
            "ids": ids,
            "change": _change_json(change, work),
            "edits": _edits_json(edits),
            "step": "만들기",
            "uploading": [],
        }
        if new_mp3 is not None:
            try:
                record["mp3"] = {
                    "path": str(new_mp3),
                    "size": new_mp3.stat().st_size,
                    "sha256": sha256_file(new_mp3),
                }
            except OSError as e:
                work.finish()
                raise EditProblem(f"고른 mp3가 없어요: {new_mp3.name}") from e
        work.save(record)
        done = _edit(lib, objects, work, record, progress, where)
        if "mp3" in record:
            assert bucket is not None
            _replace_rest(lib, objects, bucket, work, record)
        return done
    finally:
        work.release()


def _edit(
    lib: Library,
    objects: Objects,
    work: jobs.Work,
    record: dict[str, Any],
    progress: Callable[[int, int], None],
    where: Where,
) -> int:
    change = _change_from(record["change"], work)
    edits = _edits_from(record["edits"])
    cs = int(record["change_set_id"])
    if record["step"] == "저장" and lib.change_set(cs) is not None:
        return _saved(work, record)  # 커밋은 됐고 응답만 잃었다
    if _held(record):  # 저장하지 않았고, 고른 mp3가 빠진 디스크에 있다: 기록을 둔다
        raise EditProblem(jobs.PLUG_IN)
    rows = []
    for track_id in record["ids"]:
        row = lib.song(track_id)
        if row is None:
            work.finish()
            raise EditProblem("없는 곡이 있어요")
        rows.append(row)
    try:
        new_mp3 = (
            _new_mp3(record, rows[0], change, work.folder) if "mp3" in record else None
        )
        new_sound = record["mp3"]["sound"] if new_mp3 is not None else None
        made: dict[int, _Made] = {}
        with ThreadPoolExecutor(AT_ONCE) as pool:
            futures = {
                r["track_id"]: pool.submit(
                    _make, lib, objects, work.folder, r, change, new_mp3, new_sound
                )
                for r in rows
            }
            for n, (track_id, f) in enumerate(futures.items(), 1):
                made[track_id] = f.result()  # 하나라도 실패하면 여기서 던진다
                progress(n, len(rows) * 2)
        new = [m for m in made.values() if m.path is not None]
        sizes = {m.mp3.key: m.mp3.size for m in new}
        if sizes:  # 올릴 것이 없으면 목록도 읽지 않는다(요청을 아낀다)
            space.room(objects, sizes, where.jobs_dir, work.id)  # 버킷의 실제 목록
        record["uploading"] = sorted(sizes)
        record["upload_bytes"] = sizes
        work.save(record)  # 올리기 전에 이름과 크기를 적는다

        def put(m: _Made) -> int:
            assert m.path is not None
            return objects.put(m.mp3.key, m.path)

        with ThreadPoolExecutor(AT_ONCE) as pool:
            for n, _ in enumerate(pool.map(put, new), 1):
                progress(len(rows) + n, len(rows) * 2)
    except Exception as e:  # 저장 전: 취소한다
        _drop(lib, objects, where, work.id, record["uploading"])
        work.finish()
        if isinstance(e, Refused | EditProblem | Full):
            raise EditProblem(str(e)) from e
        raise
    record["step"] = "저장"
    unsure = _attempt(work, record)  # 커밋 전에 적는다. 다시 켜면 이 번호로 묻는다
    mp3s = {t: m.mp3 for t, m in made.items()}
    try:
        _commit(
            lambda: lib.edit(record["ids"], change, mp3s, edits, cs),
            lambda: lib.change_set(cs) is not None,
            where,
            unsure=unsure,
        )
    except Refused as e:  # 규칙 위반: 커밋되지 않았다
        _drop(lib, objects, where, work.id, record["uploading"])
        work.finish()
        raise EditProblem(str(e)) from e
    return _saved(work, record)


# ── mp3 바꾸기의 저장 뒤: 곡 추가와 같다(백업 → 대조 → 고른 파일 지우기)
def _replace_rest(
    lib: Library,
    objects: Objects,
    bucket: backup.Bucket,
    work: jobs.Work,
    record: dict[str, Any],
) -> None:
    from . import archive, batch

    if record["step"] == "백업":
        jobs.retry(lambda: archive.take(lib, objects, bucket), base=5, what="백업")
        record["step"] = "대조"
        work.save(record)
    if record["step"] == "대조":
        (track_id,) = record["ids"]
        row = lib.song(track_id)
        sound = str(record["mp3"]["sound"])
        problems: list[str] = []
        if row is None or row["sound_sha256"] != sound:
            problems.append("오라클의 값이 달라요")
        else:
            got = backup.read(bucket)
            problems += batch.check_one(
                objects, got, row, work.folder / "check.mp3", sound
            )
        if problems:
            raise EditProblem(
                "대조가 맞지 않아 고른 mp3를 지우지 않았어요: " + ", ".join(problems)
            )
        record["step"] = "지우기"
        work.save(record)
    if record["step"] == "지우기":
        path = Path(record["mp3"]["path"])
        if not path.exists() and jobs.unplugged(path):
            raise EditProblem(jobs.PLUG_IN)  # 기록을 두고, 꽂은 뒤 켜면 지운다
        if path.exists() and sha256_file(path) == record["mp3"]["sha256"]:
            batch._remove(path)
        pair = path.with_name(f"._{path.name}")
        if pair.is_file():
            batch._remove(pair)
        work.finish()


# ── 삭제
def delete(lib: Library, track_ids: Sequence[int], where: Where | None = None) -> int:
    """곡을 지운다. 7일 안에는 되돌린다. 되돌리기 번호를 돌려준다."""
    where = where or Where()
    work = jobs.Work(jobs.new_id("삭제"), where.jobs_dir, where.work_dir).lock()
    try:
        record: dict[str, Any] = {
            "kind": "삭제",
            "change_set_id": lib.new_change_set_id(),
            "ids": sorted(set(track_ids)),
            "step": "저장",
        }
        work.save(record)
        return _delete(lib, work, record, where)
    finally:
        work.release()


def _delete(lib: Library, work: jobs.Work, record: dict[str, Any], where: Where) -> int:
    cs = int(record["change_set_id"])
    if lib.change_set(cs) is not None:
        return _saved(work, record)  # 커밋은 됐고 응답만 잃었다. 다시 쓰지 않는다
    unsure = _attempt(work, record)
    try:
        _commit(
            lambda: lib.delete(record["ids"], cs),
            lambda: lib.change_set(cs) is not None,
            where,
            unsure=unsure,
        )
    except Refused as e:
        work.finish()
        raise EditProblem(str(e)) from e
    return _saved(work, record)


# ── 되돌리기
def undo(
    lib: Library, objects: Objects, change_set_id: int, where: Where | None = None
) -> Undone:
    """화면이 보낸 번호를 되돌린다. 이미 되돌렸으면 아무것도 하지 않는다."""
    where = where or Where()
    found = lib.change_set(change_set_id)
    if found is None:
        raise EditProblem("7일이 지나 되돌릴 수 없어요")
    if found["undone_at"] is not None:
        return Undone(change_set_id, str(found["kind"]), [], [], already=True)
    work = jobs.Work(jobs.new_id("되돌리기"), where.jobs_dir, where.work_dir).lock()
    try:
        record: dict[str, Any] = {
            "kind": "되돌리기",
            "change_set_id": change_set_id,
            "candidates": lib.undo_candidates(change_set_id),  # 지우기 전에 적는다
            "step": "저장",
        }
        work.save(record)
        return _undo(lib, objects, work, record, where)
    finally:
        work.release()


def _undo(
    lib: Library,
    objects: Objects,
    work: jobs.Work,
    record: dict[str, Any],
    where: Where,
) -> Undone:
    cs = int(record["change_set_id"])
    got: list[Undone] = []

    def asked() -> bool:
        found = lib.change_set(cs)
        return found is not None and found["undone_at"] is not None

    if record["step"] == "저장":
        try:
            unsure = _attempt(work, record)
            _commit(lambda: got.append(lib.undo(cs)), asked, where, unsure=unsure)
        except Refused as e:
            work.finish()
            raise EditProblem(str(e)) from e
        record["step"] = "지우기"
        work.save(record)
    _drop(lib, objects, where, work.id, record["candidates"])  # 되돌림이 적힌 뒤
    record["candidates"] = []
    _saved(work, record)
    return got[0] if got else Undone(cs, "", [], [], already=True)


# ── 다시 켰을 때
def recover(
    lib: Library,
    objects: Objects,
    where: Where | None = None,
    bucket: backup.Bucket | None = None,
) -> list[str]:
    """덜 끝난 수정, 삭제, 되돌리기를 끝낸다. 백업만 남은 일의 이름을 돌려준다.

    끝내지 못한 것(연결이 없음 등)은 기록을 남기고 다음에 다시 한다.
    """
    where = where or Where()
    waiting: list[str] = []
    for id in jobs.unfinished(None, where.jobs_dir):
        if not id.startswith(KINDS):
            continue
        try:
            work = jobs.Work(id, where.jobs_dir, where.work_dir).lock()
        except jobs.Busy:
            continue
        try:
            record = work.load()
            after_save = "mp3" in record and record["step"] in (
                "백업",
                "대조",
                "지우기",
            )
            if record["step"] != "백업" and not after_save:
                kind = record["kind"]
                if kind == "수정":
                    _edit(lib, objects, work, record, lambda _d, _t: None, where)
                elif kind == "삭제":
                    _delete(lib, work, record, where)
                else:
                    _undo(lib, objects, work, record, where)
            if "mp3" in record and bucket is not None:
                _replace_rest(lib, objects, bucket, work, record)
            if work.record.exists():
                waiting.append(id)
        except Exception as e:  # noqa: BLE001 - 다음에 켤 때 다시 한다
            log.warning("이어서 끝내지 못함(%s): %s", id, e)
        finally:
            work.release()
    return waiting


def _held(record: dict[str, Any]) -> bool:
    """저장하지 않은 mp3 바꾸기인데, 고른 파일이 빠진 디스크에 있어 지금은 할 수 없다.

    이때 취소하면(기록을 지우면) 저장하지 않은 바꾸기가 사라진다. 기록을 두고 기다린다.
    저장됐는지 모르는 경우(`저장`)는 DB에 먼저 물은 뒤에 부른다.
    """
    if "mp3" not in record:
        return False
    path = Path(record["mp3"]["path"])
    return not path.exists() and jobs.unplugged(path)


def finish_saved(before: float, where: Where | None = None) -> int:
    """`before` 전에 저장을 마친 일의 기록을 지운다(그 뒤의 백업에 들었다). 지운 수."""
    where = where or Where()
    n = 0
    for id in jobs.unfinished(None, where.jobs_dir):
        if not id.startswith(KINDS):
            continue
        try:
            work = jobs.Work(id, where.jobs_dir, where.work_dir).lock()
        except jobs.Busy:
            continue
        try:
            record = work.load()
            done = record.get("step") == "백업" and "mp3" not in record
            if done and record.get("saved_at", 1e18) <= before:
                work.finish()
                n += 1
        except OSError, ValueError:
            pass
        finally:
            work.release()
    return n


def purge(lib: Library, objects: Objects) -> int:
    """7일이 지난 것을 지운다. 지운 mp3 수."""
    done = lib.purge()
    objects.delete(done.orphans)
    return len(done.orphans)
