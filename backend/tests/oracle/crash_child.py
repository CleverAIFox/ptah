"""강제 종료 시험의 자식 프로세스(ADR-0014).

`test_crash`가 따로 띄운다. 일 하나(곡 넣기, 수정, 삭제, 되돌리기)를 하다가 N번째
바깥 쓰기·지우기의 바로 앞이나 바로 뒤에서 스스로 죽는다(`os._exit`, 강제 종료와 같다).
`recover`는 앱을 다시 켠 것처럼 덜 끝난 일을 끝낸다.

바깥 쓰기·지우기: Object Storage에 올리기·지우기, 허깅페이스 백업에 올리기·지우기,
DB 커밋(add, edit, delete, undo), 원본 파일 지우기.

mp3 바꾸기(replace)는 저장 뒤 백업, 대조, 고른 파일 지우기까지 한 번에 한다.

인자는 JSON 하나다: root, scenario, phase(do|recover), crash_at(없으면 끝까지), ids, cs.
끝까지 가면 지난 지점 수를 root/points.txt에 적는다.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import oracledb
from fakes import picked, spelling

from ptah import archive, backup, batch, edits, jobs
from ptah.library import Change, Library
from ptah.objects import DirObjects

OWNER = "PTAH_OWNER_T"
APP = "PTAH_APP_T"
KILLED = 137

args = json.loads(sys.argv[1])
root = Path(args["root"])
crash_at: int | None = args.get("crash_at")
lock = threading.Lock()
points = {"n": 0}


def tick() -> None:
    with lock:
        points["n"] += 1
        if crash_at is not None and points["n"] == crash_at:
            os._exit(KILLED)  # 뒷정리 없이 죽는다


def hook(owner: object, name: str) -> None:
    real = getattr(owner, name)

    def wrapped(*a: object, **k: object) -> object:
        tick()  # 바로 앞
        out = real(*a, **k)
        tick()  # 바로 뒤(일은 됐고 답을 받기 전)
        return out

    setattr(owner, name, wrapped)


def broke(rule: str) -> None:
    with (root / "violations.txt").open("a", encoding="utf-8") as f:
        f.write(rule + "\n")


def guard_objects_delete(real):  # noqa: ANN001, ANN201
    def delete(self, keys):  # noqa: ANN001, ANN202
        if lib.mp3_keys() & set(keys):  # 지운 곡과 되돌리기 기록이 가리키는 것도
            broke("DB가 가리키는 mp3를 지우려 함")
        return real(self, keys)

    return delete


def guard_remove(real):  # noqa: ANN001, ANN201
    def remove(path):  # noqa: ANN001, ANN202
        try:
            saved = {str(r["mp3_key"]) for r in backup.read(bucket).tables["track"]}
        except backup.BackupError:
            saved = set()
        if not {str(r["mp3_key"]) for r in lib.songs()} <= saved:
            broke("백업에 들기 전에 원본을 지우려 함")
        return real(path)

    return remove


DirObjects.delete = guard_objects_delete(DirObjects.delete)  # type: ignore[method-assign]
batch._remove = guard_remove(batch._remove)

for cls, names in (
    (DirObjects, ("put", "delete")),
    (backup.DirBucket, ("put", "delete")),
    (Library, ("add", "edit", "delete", "undo")),
):
    for name in names:
        hook(cls, name)
hook(batch, "_remove")

pool = oracledb.create_pool(
    user=APP,
    password=os.environ["PTAH_TEST_ORACLE_PASSWORD"],
    dsn=os.environ["PTAH_TEST_ORACLE_DSN"],
    min=0,
    max=4,
)
lib = Library(pool.acquire, schema=OWNER)
objects = DirObjects(root / "objects")
bucket = backup.DirBucket(root / "hf")
where = edits.Where(root / "jobs", root / "work", lambda _s: None)
tools = batch.Tools(
    lib,
    objects,
    bucket,
    spelling(("웬지", "왠지")),
    lambda *_: "맞음",
    "시험 모델",
    sleep=lambda _s: None,
    jobs_dir=where.jobs_dir,
    work_dir=where.work_dir,
)


def back_up() -> None:
    """앱의 백업과 같다(Context._back_up). 백업 전에 저장을 마친 기록을 지운다."""
    started = time.time()
    archive.take(lib, objects, bucket)
    edits.finish_saved(started, where)


scenario = args["scenario"]
if args["phase"] == "do":
    if scenario == "add":
        folders = sorted(d for d in (root / "in").rglob("*") if d.is_dir())
        batch.run(picked(root / "in", *folders).plan(), tools)
    elif scenario == "edit":
        edits.edit(lib, objects, args["ids"], Change(artist="새가수"), where=where)
        back_up()
    elif scenario == "replace":  # 한 곡의 mp3를 바꾸고 가수도 바꾼다
        new = root / "in" / "갑-가 (새 녹음).mp3"
        edits.edit(
            lib,
            objects,
            args["ids"][:1],
            Change(artist="새가수"),
            where=where,
            new_mp3=new,
            bucket=bucket,
        )
    elif scenario == "delete":
        edits.delete(lib, args["ids"], where)
        back_up()
    elif scenario == "undo":
        edits.undo(lib, objects, args["cs"], where)
        back_up()
    else:
        raise SystemExit(f"모르는 일: {scenario}")
else:  # 다시 켰다
    jobs.sweep(where.jobs_dir, where.work_dir)
    waiting = edits.recover(lib, objects, where, bucket)
    for id in batch.pending(where.jobs_dir):
        batch.resume(id, tools)  # 사용자가 "계속"을 누른다
    if waiting:
        back_up()
(root / "points.txt").write_text(str(points["n"]))
pool.close()
