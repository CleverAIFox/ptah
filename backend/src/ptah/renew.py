"""이미 있는 곡의 완성본을 지금 규칙으로 한 번 다시 만든다(ADR-0014 인코더 표시).

수정과 같은 저장 규칙을 쓴다: 만들기 → 올리기 → DB → 백업 → 대조 → 옛 완성본 지우기.
되돌리기 목록에 넣지 않고 확인 도장은 둔다(mp3 칸만 바꾼다). 옛 완성본은 고아 정리에
맡기지 않고 목록으로 지운다(한꺼번에 100개면 고아 정리의 10% 한도에 걸린다). DB나
되돌리기 기록이 아직 가리키는 옛 완성본은 지우지 않는다.

먼저 받은 mp3가 DB의 옛 소리 지문과 같은지 본다(이름표를 0으로 보지 않는 옛 셈).

48kHz가 아닌 곡은 48kHz로 맞춘 뒤 완성본을 만든다(`resample`). 소리 지문은 맞춘 뒤의
소리로 새로 셈한다. 48kHz인 곡은 소리를 바꾸지 않는다. 도구의 판이 바뀌었고 아직
저장하기 전이면 만들기부터 다시 한다. 맞추면 길이가 늘어 적은 길이와 1초 넘게 달라지는
곡은 보류한다(그대로 두고 `held`로 센다. 사용자 지시 2026-12-29).
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import archive, backup, batch, edits, jobs, mp3, resample, space
from .finish import fingerprint
from .ingest import LENGTH_LIMIT_SEC, mp3_seconds
from .library import Change, Library, Mp3, Refused
from .objects import Objects, sha256_file

KIND = "다시만들기"


class RenewProblem(Exception):
    """다시 만들기를 마치지 못했다. 기록이 남아 다음에 이어 한다."""


@dataclass
class Renewed:
    """한 일의 결과. 보고에 그대로 쓴다."""

    made: int = 0  # 다시 만든 곡
    resampled: int = 0  # 그 가운데 48kHz로 맞춘 곡
    unchanged_files: int = 0  # 다시 만들었어도 파일이 그대로인 곡(같은 이름)
    held: int = 0  # 48kHz로 맞추면 1초 규칙을 넘어 그대로 둔 곡
    same: int = 0  # 이미 지금 규칙인 곡
    labels: dict[str, int] = field(
        default_factory=dict
    )  # 받은 mp3의 이름표 상태별 곡 수
    low: dict[str, int] = field(default_factory=dict)  # 320kbps가 아닌 곡: 알림별 수
    deleted: int = 0  # 지운 옛 완성본
    kept: list[str] = field(
        default_factory=list
    )  # 아직 가리키는 곳이 있어 둔 옛 완성본


def run(
    lib: Library,
    objects: Objects,
    bucket: backup.Bucket,
    where: edits.Where | None = None,
    progress: Callable[[str, int, int], None] = lambda _s, _d, _t: None,
) -> Renewed:
    """덜 끝난 다시 만들기가 있으면 그것을 잇고, 없으면 새로 한다."""
    where = where or edits.Where()
    left = jobs.unfinished(KIND, where.jobs_dir)
    id = left[0] if left else jobs.new_id(KIND)
    work = jobs.Work(id, where.jobs_dir, where.work_dir).lock()
    try:
        record: dict[str, Any] = (
            work.load() if left else {"kind": KIND, "step": "만들기"}
        )
        return _go(lib, objects, bucket, where, work, record, progress)
    finally:
        work.release()


def _go(
    lib: Library,
    objects: Objects,
    bucket: backup.Bucket,
    where: edits.Where,
    work: jobs.Work,
    record: dict[str, Any],
    progress: Callable[[str, int, int], None],
) -> Renewed:
    if record["step"] == "올리기" and not all(
        (work.folder / f"{t}.mp3").exists() for t in record["made"]
    ):
        record["step"] = "만들기"  # 작업 폴더가 지워졌다: 다시 만든다(결과는 같다)
    stale = record.get("resampled") and record.get("converter") != resample.CONVERTER_ID
    if stale and (
        record["step"] == "올리기"
        or (record["step"] == "저장" and not record.get("tried"))
    ):
        record["step"] = "만들기"  # 도구 판이 바뀌었고 아직 저장 전: 원본에서 다시
    if record["step"] == "만들기":
        _make_all(lib, objects, work, record, progress)
        if not record["made"]:
            work.finish()
            return _result(record)
        record["step"] = "올리기"
        work.save(record)
    made = {
        int(t): (
            str(m["old"]),
            Mp3(m["key"], m["size"], m["ms"], m["tags"], m["sound"]),
        )
        for t, m in record["made"].items()
    }
    if record["step"] == "올리기":
        _upload(objects, where, work, record, made, progress)
        record["step"] = "저장"
        work.save(record)
    if record["step"] == "저장":
        _save(lib, objects, where, work, record, made)
    if record["step"] == "백업":
        progress("백업", 0, 1)
        jobs.retry(lambda: archive.take(lib, objects, bucket), base=5, what="백업")
        record["step"] = "대조"
        work.save(record)
    if record["step"] == "대조":
        _compare(lib, objects, bucket, work, made, progress)
        record["step"] = "지우기"
        work.save(record)
    if record["step"] == "지우기":
        olds = sorted({old for old, m in made.values() if old != m.key})
        record["unchanged_files"] = sum(old == m.key for old, m in made.values())
        keep = edits.keep_keys(lib, where.jobs_dir, work.id)
        gone = [k for k in olds if k not in keep]
        if gone:
            jobs.retry(lambda: objects.delete(gone), what="옛 완성본 지우기")
        record["deleted"] = len(gone)
        record["kept"] = [k for k in olds if k in keep]
        work.save(record)
        work.finish()
    return _result(record)


def _result(record: dict[str, Any]) -> Renewed:
    return Renewed(
        made=len(record.get("made", {})),
        resampled=int(record.get("resampled", 0)),
        unchanged_files=int(record.get("unchanged_files", 0)),
        held=int(record.get("held", 0)),
        same=int(record.get("same", 0)),
        labels=dict(record.get("labels", {})),
        low=dict(record.get("low", {})),
        deleted=int(record.get("deleted", 0)),
        kept=list(record.get("kept", [])),
    )


def _make_all(
    lib: Library,
    objects: Objects,
    work: jobs.Work,
    record: dict[str, Any],
    progress: Callable[[str, int, int], None],
) -> None:
    rows = lib.songs()
    made: dict[str, dict[str, Any]] = {}
    labels: Counter[str] = Counter()
    low: Counter[str] = Counter()
    same = resampled = held = 0
    for n, short in enumerate(rows, 1):
        progress("만들기", n - 1, len(rows))
        row = lib.song(int(short["track_id"]))
        if row is None:
            continue
        found = lib.art(int(row["album_id"]))
        if found is None:
            raise RenewProblem(f"{row['artist']} - {row['title']}: 앨범아트가 없어요")
        art, mime = found
        tags = edits._tags(row, Change(), art, mime)
        want = fingerprint(tags, hashlib.sha256(art).hexdigest())
        if want == row["mp3_tags"]:
            same += 1
            continue
        track_id = int(row["track_id"])
        source = work.folder / f"{track_id}-source.mp3"
        target = work.folder / f"{track_id}.mp3"
        objects.download(str(row["mp3_key"]), source)
        try:
            old_rule = mp3.sound(source, label_zeroed=False)
            if row["sound_sha256"] not in (old_rule, mp3.sound(source)):
                raise RenewProblem(
                    f"{row['artist']} - {row['title']}: 받은 mp3가 DB의 지문과 달라요"
                )
            labels[mp3.label(source)] += 1
            if note := mp3.quality(source):
                low[note] += 1
            try:
                base = resample.prepared(source, work.folder)  # 48kHz면 그대로
                gap = abs(round(mp3_seconds(base) * 1000) - int(row["duration_ms"]))
                if base != source and gap >= LENGTH_LIMIT_SEC * 1000:
                    held += 1  # 맞추면 1초 규칙을 넘는다: 이 곡은 보류한다
                    base.unlink(missing_ok=True)
                    continue
                resampled += base != source
                mp3.make(base, target, tags)  # 이름표와 CRC 11바이트 말고는 같다
            except mp3.BadMp3 as e:  # NotConverted도 여기로 온다
                raise RenewProblem(f"{row['artist']} - {row['title']}: {e}") from e
            sound = mp3.sound(target)
            if sound != mp3.sound(base):
                raise RenewProblem(f"{row['artist']} - {row['title']}: 소리가 달라요")
            if base != source:
                base.unlink(missing_ok=True)
        finally:
            source.unlink(missing_ok=True)
        made[str(track_id)] = {
            "old": str(row["mp3_key"]),
            "key": sha256_file(target),
            "size": target.stat().st_size,
            "ms": round(mp3_seconds(target) * 1000),
            "tags": want,
            "sound": sound,
        }
    progress("만들기", len(rows), len(rows))
    record |= {
        "made": made,
        "same": same,
        "labels": labels,
        "low": low,
        "resampled": resampled,
        "held": held,
        "converter": resample.CONVERTER_ID,
    }
    work.save(record)


def _upload(
    objects: Objects,
    where: edits.Where,
    work: jobs.Work,
    record: dict[str, Any],
    made: dict[int, tuple[str, Mp3]],
    progress: Callable[[str, int, int], None],
) -> None:
    sizes = {m.key: m.size for _old, m in made.values()}
    space.room(objects, sizes, where.jobs_dir, work.id)  # 버킷의 실제 목록
    record["uploading"] = sorted(sizes)
    record["upload_bytes"] = sizes
    work.save(record)  # 올리기 전에 이름과 크기를 적는다
    for n, (track_id, (_old, m)) in enumerate(made.items(), 1):
        progress("올리기", n - 1, len(made))
        path = work.folder / f"{track_id}.mp3"
        jobs.retry(lambda m=m, path=path: objects.put(m.key, path), what="mp3 올리기")
        head = objects.ranged(m.key, 0, 9)
        if head.size != m.size or b"".join(head.body) != path.read_bytes()[:10]:
            raise RenewProblem(f"{track_id}번 곡: 올린 mp3가 달라요")
    progress("올리기", len(made), len(made))


def _save(
    lib: Library,
    objects: Objects,
    where: edits.Where,
    work: jobs.Work,
    record: dict[str, Any],
    made: dict[int, tuple[str, Mp3]],
) -> None:
    keys = {m.key for _old, m in made.values()}

    def asked() -> bool:
        return set(lib.tracks_by_mp3(sorted(keys))) == keys

    if record.get("tried") and asked():  # 커밋은 됐고 응답만 잃었다
        pass
    else:
        unsure = edits._attempt(work, record)
        try:
            edits._commit(lambda: lib.renew_mp3(made), asked, where, unsure=unsure)
        except Refused as e:  # 규칙 위반: 커밋되지 않았다. 올린 것을 치운다
            edits._drop(lib, objects, where, work.id, record["uploading"])
            work.finish()
            raise RenewProblem(str(e)) from e
    record["step"] = "백업"
    record["uploading"] = []
    work.save(record)
    work.drop_files()


def _compare(
    lib: Library,
    objects: Objects,
    bucket: backup.Bucket,
    work: jobs.Work,
    made: dict[int, tuple[str, Mp3]],
    progress: Callable[[str, int, int], None],
) -> None:
    got = backup.read(bucket)
    problems: list[str] = []
    for n, (track_id, (_old, m)) in enumerate(made.items(), 1):
        progress("대조", n - 1, len(made))
        row = lib.song(track_id)
        if row is None or (row["mp3_key"], row["sound_sha256"]) != (m.key, m.sound):
            problems.append(f"{track_id}번 곡: 오라클의 값이 달라요")
            continue
        problems += batch.check_one(
            objects, got, row, work.folder / "check.mp3", m.sound
        )
    if problems:
        raise RenewProblem(
            "대조가 맞지 않아 옛 완성본을 지우지 않았어요: " + ", ".join(problems)
        )
    progress("대조", len(made), len(made))
