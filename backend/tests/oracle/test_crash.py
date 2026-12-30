"""꺼져도 맞게 끝나나: 바깥 쓰기·지우기의 앞뒤에서 죽이고 다시 켠다(ADR-0014).

일(곡 넣기, 수정, 삭제, 되돌리기)마다 먼저 끊김 없이 한 번 돌려 지점 수와 결과를 얻는다.
그다음 지점마다 같은 처음 상태에서 자식 프로세스를 그 지점에서 죽이고, 작업 폴더
(Caches/Ptah/work)를 지운 뒤 다시 켠다. 끝 결과가 한 번에 끝낸 것과 같아야 한다:
곡(DB), mp3(Object Storage), 백업, 되돌리기 기록, 남은 원본, 진행 기록과 작업 폴더.

번호(_id)는 비교하지 않는다(자동 번호는 되돌린 트랜잭션도 번호를 쓴다). 때(_at)는
있고 없음만 견준다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import oracledb
import pytest
from fakes import mp3 as fake_mp3

from ptah import archive, backup, edits, resample
from ptah.library import Change, Library
from ptah.objects import DirObjects

from .conftest import CLEAR
from .test_edits import made
from .test_library import JPEG, lib  # noqa: F401 - 픽스처

__all__ = ["lib"]

CHILD = Path(__file__).with_name("crash_child.py")
TESTS = Path(__file__).parents[1]
KILLED = 137


def _child(args: dict[str, Any]) -> int:
    env = {**os.environ, "PYTHONPATH": str(TESTS)}
    done = subprocess.run(
        [sys.executable, str(CHILD), json.dumps(args)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if done.returncode not in (0, KILLED):
        raise AssertionError(
            f"자식이 실패함({done.returncode}):\n{done.stderr[-3000:]}"
        )
    return done.returncode


def _originals(folder: Path) -> None:
    """곡 둘(맞춤법을 고칠 곡과 연주곡)을 폴더 셋에 나눠 둔다. 맥의 찌꺼기도 둔다.

    연주곡은 44.1kHz라 48kHz로 맞춘다(resample).
    """
    from test_resample import song, written

    songs, words, arts = folder / "노래", folder / "가사", folder / "앨범아트"
    for d in (songs, words, arts):
        d.mkdir(parents=True)
        (d / ".DS_Store").write_bytes(b"finder")
        (folder / f"._{d.name}").write_bytes(b"apple double")  # 폴더의 짝
    (folder / "list.txt").write_text(
        "가곡/갑가수//가 앨범///3:00\n나곡/을가수//나 앨범///0:31\n", encoding="utf-8"
    )
    (songs / "갑가수-가곡.mp3").write_bytes(fake_mp3(180))
    (songs / "._갑가수-가곡.mp3").write_bytes(b"apple double")
    (songs / "._.DS_Store").write_bytes(b"apple double")
    written(songs / "을가수-나곡.mp3", song(31), 44100)
    (words / "가곡.txt").write_text("웬지 좋아\n그래", encoding="utf-8")
    (words / "나곡.txt").write_text("", encoding="utf-8")  # 연주곡
    (arts / "가 앨범.jfif").write_bytes(JPEG)
    (arts / "나 앨범.jfif").write_bytes(JPEG + b"2")
    (arts / "._사라진 그림.jfif").write_bytes(b"apple double")  # 짝을 잃은 것


def _picked(folder: Path):  # noqa: ANN202
    from fakes import picked

    return picked(folder, *sorted(d for d in folder.rglob("*") if d.is_dir()))


def _back_up(
    lib: Library, objects: DirObjects, bucket: backup.Bucket, where: edits.Where
) -> None:
    started = time.time()
    archive.take(lib, objects, bucket)
    edits.finish_saved(started, where)


def _start(
    scenario: str, root: Path, lib: Library, owner: oracledb.Connection
) -> dict[str, Any]:
    """처음 상태를 만든다. 실행마다 똑같다."""
    cur = owner.cursor()
    for table in CLEAR:
        cur.execute(f"DELETE FROM {table}")
    owner.commit()
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    args: dict[str, Any] = {"root": str(root), "scenario": scenario}
    if scenario == "add":
        _originals(root / "in")
        return args
    objects = DirObjects(root / "objects")
    bucket = backup.DirBucket(root / "hf")
    where = edits.Where(root / "jobs", root / "work", lambda _s: None)
    src = root / "src"
    src.mkdir()
    if scenario == "renew":
        from .test_renew import old_song

        ids = lib.add(
            [
                old_song(objects, src, "가", "lavc"),
                old_song(objects, src, "나", "lame", 44100),
            ]
        )
    else:
        ids = lib.add([made(objects, src, t, "갑") for t in ("가", "나")])
    shutil.rmtree(src)
    _back_up(lib, objects, bucket, where)
    args["ids"] = ids
    if scenario == "mixed":  # 새 곡 둘과, 목록에 없는 바꿀 mp3를 한 폴더에
        _originals(root / "in")
        swap = root / "in" / "노래" / "갑-가.mp3"  # 앱이 내려받은 이름 그대로
        swap.write_bytes(fake_mp3(180, take=7))
        swap.with_name(f"._{swap.name}").write_bytes(b"apple double")
    if scenario == "replace":
        (root / "in").mkdir()
        new = root / "in" / "갑-가 (새 녹음).mp3"
        new.write_bytes(fake_mp3(180, take=7))  # 다른 녹음, 같은 길이
        new.with_name(f"._{new.name}").write_bytes(b"apple double")
    if scenario == "undo":
        args["cs"] = edits.edit(lib, objects, ids, Change(artist="새가수"), where=where)
        _back_up(lib, objects, bucket, where)
    return args


def _rows(rows: list[dict[str, Any]]) -> list[str]:
    out = []
    for r in rows:
        kept = {
            k: (v is not None if k.endswith("_at") else v)
            for k, v in r.items()
            if not k.endswith("_id")
        }
        out.append(json.dumps(kept, sort_keys=True, ensure_ascii=False, default=str))
    return sorted(out)


def _state(root: Path, lib: Library) -> dict[str, Any]:
    """끝 결과. 한 번에 끝낸 것과 견준다."""
    bucket = backup.DirBucket(root / "hf")
    got = backup.read(bucket)
    manifests = [json.loads(bucket.get(n)) for n in bucket.list("manifests/")]
    used = {t["path"] for m in manifests for t in m["tables"].values()}
    used |= {f"files/{k}" for m in manifests for k in m["files"]}

    def tree(p: Path) -> list[str]:
        if not p.exists():
            return []
        return sorted(str(f.relative_to(p)) for f in p.rglob("*"))  # 폴더도

    return {
        "db": {t: _rows(rows) for t, rows in lib.dump().items()},
        "mp3": sorted(DirObjects(root / "objects").list()),
        "backup": {t: _rows(rows) for t, rows in got.tables.items()},
        "backup_files": sorted(got.manifest["files"]),
        "backup_leftovers": sorted(
            p
            for p in [*bucket.list("files/"), *bucket.list("tables/")]
            if p not in used
        ),
        "originals": tree(root / "in") if (root / "in").exists() else ["없음"],
        "records": tree(root / "jobs"),
        "work": tree(root / "work"),
        "violations": (root / "violations.txt").read_text().splitlines()
        if (root / "violations.txt").exists()
        else [],
    }


@pytest.mark.parametrize(
    "scenario", ["add", "edit", "replace", "delete", "undo", "renew", "mixed"]
)
def test_killed_anywhere_ends_like_one_go(
    scenario: str, lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    root = tmp_path / "r"
    args = _start(scenario, root, lib, oracle_owner)
    assert _child({**args, "phase": "do"}) == 0
    points = int((root / "points.txt").read_text())
    want = _state(root, lib)
    assert want["records"] == [] and want["work"] == []  # 한 번에 끝내도 흔적이 없다
    if scenario in ("add", "mixed"):
        assert want["originals"] == ["없음"]  # 찌꺼기, 빈 폴더, 폴더의 짝까지 지웠다
    if scenario == "mixed":  # 새 곡 둘이 들고, 바꾼 곡은 소리만 바뀌었다
        rows = {r["title"]: r for r in lib.songs()}
        assert sorted(rows) == ["가", "가곡", "나", "나곡"]
        assert rows["가"]["sound_sha256"] != rows["나"]["sound_sha256"]
        assert rows["가"]["artist"] == "갑" and rows["가"]["album"] == "앨범"
    if scenario == "replace":
        assert want["originals"] == []  # 고른 mp3와 그 짝을 지웠다
    assert want["backup_leftovers"] == [] and want["violations"] == []
    if scenario in ("add", "renew"):  # 44.1kHz였던 곡까지 모두 48kHz다
        objects = DirObjects(root / "objects")
        for key in want["mp3"]:
            path = tmp_path / "rate.mp3"
            objects.download(key, path)
            assert resample.sample_rate(path) == 48000
    assert points >= 2
    for k in range(1, points + 1):
        where = f"{scenario}: {k}/{points} 지점({'앞' if k % 2 else '뒤'})"
        for wipe in (True, False):  # Caches가 날아가도, 그대로 남아도
            args = _start(scenario, root, lib, oracle_owner)
            assert _child({**args, "phase": "do", "crash_at": k}) == KILLED, k
            if wipe:
                shutil.rmtree(root / "work", ignore_errors=True)
            assert _child({**args, "phase": "recover"}) == 0, k
            got = _state(root, lib)
            assert got == want, f"{where}, 작업 폴더 {'지움' if wipe else '둠'}"
            assert _child({**args, "phase": "recover"}) == 0, k  # 한 번 더 켜도
            assert _state(root, lib) == got, f"{where}: 두 번째로 켰더니 달라짐"


# ── 한 프로세스 안에서: 커밋됐는데 답만 잃음 / 커밋 안 됨
class Lost(Exception):
    """커밋 뒤 답이 오기 전에 연결이 끊김."""


def _answer_lost(lib: Library, name: str) -> None:
    """lib.<name>이 한 번은 커밋한 뒤 답 대신 오류를 낸다."""
    real = getattr(lib, name)
    calls = {"n": 0}

    def once(*a: object, **k: object) -> object:
        calls["n"] += 1
        out = real(*a, **k)
        if calls["n"] == 1:
            raise Lost("커밋 뒤 끊김")
        return out

    setattr(lib, name, once)


def _not_committed(lib: Library, name: str) -> None:
    """lib.<name>이 한 번은 커밋하지 못하고 오류를 낸다."""
    real = getattr(lib, name)
    calls = {"n": 0}

    def once(*a: object, **k: object) -> object:
        calls["n"] += 1
        if calls["n"] == 1:
            raise Lost("커밋 전 끊김")
        return real(*a, **k)

    setattr(lib, name, once)


def _tools(lib: Library, root: Path):  # noqa: ANN202
    from fakes import spelling

    from ptah import batch

    return batch.Tools(
        lib,
        DirObjects(root / "objects"),
        backup.DirBucket(root / "hf"),
        spelling(("웬지", "왠지")),
        lambda *_: "맞음",
        "시험 모델",
        sleep=lambda _s: None,
        jobs_dir=root / "jobs",
        work_dir=root / "work",
    )


@pytest.mark.parametrize("trouble", [_answer_lost, _not_committed])
def test_add_save_trouble_ends_like_one_go(
    trouble,
    lib: Library,
    oracle_owner: oracledb.Connection,
    tmp_path: Path,  # noqa: ANN001
) -> None:
    """커밋 뒤 답을 잃으면 DB에 물어 이어 가고(전에는 "취소했어요" 뒤 "이미 있어요"만
    되풀이), 커밋되지 않았으면 다시 저장한다. 어느 쪽이든 끝까지 간다."""
    from ptah import batch

    root = tmp_path / "r"
    _start("add", root, lib, oracle_owner)
    trouble(lib, "add")
    state = batch.run(_picked(root / "in").plan(), _tools(lib, root))
    assert state.step == 7
    got = _state(root, lib)
    assert len(got["db"]["track"]) == 2 and len(got["mp3"]) == 2
    assert got["originals"] == ["없음"] and got["records"] == [] and got["work"] == []


@pytest.mark.parametrize("trouble", [_answer_lost, _not_committed])
def test_edit_save_trouble_keeps_new_mp3(
    trouble,
    lib: Library,
    oracle_owner: oracledb.Connection,
    tmp_path: Path,  # noqa: ANN001
) -> None:
    """수정의 커밋 결과를 모를 때 새 mp3를 지우지 않는다(전에는 바로 지웠다)."""
    root = tmp_path / "r"
    args = _start("edit", root, lib, oracle_owner)
    where = edits.Where(root / "jobs", root / "work", lambda _s: None)
    objects = DirObjects(root / "objects")
    trouble(lib, "edit")
    cs = edits.edit(lib, objects, args["ids"], Change(artist="새가수"), where=where)
    assert lib.change_set(cs) is not None
    rows = lib.songs()
    assert {r["artist"] for r in rows} == {"새가수"}
    have = objects.list()
    assert all(r["mp3_key"] in have for r in rows)  # 곡이 가리키는 mp3가 있다


def test_edit_unknown_keeps_record_and_finishes_later(
    lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    """DB에 끝내 묻지 못하면 기록과 새 mp3를 두고, 다시 켜면 끝낸다."""
    root = tmp_path / "r"
    args = _start("edit", root, lib, oracle_owner)
    where = edits.Where(root / "jobs", root / "work", lambda _s: None)
    objects = DirObjects(root / "objects")
    real_edit, real_ask = lib.edit, lib.change_set
    gone = {"net": False}

    def lost(*a: Any, **k: Any) -> object:
        real_edit(*a, **k)  # 커밋은 됐다
        gone["net"] = True  # 그 뒤로 DB에 닿지 않는다
        raise Lost("끊김")

    def ask(cs: int) -> object:
        if gone["net"]:
            raise Lost("닿지 않음")
        return real_ask(cs)

    lib.edit = lost  # type: ignore[method-assign]
    lib.change_set = ask  # type: ignore[method-assign]
    with pytest.raises(edits.EditProblem, match="저장됐는지 아직 몰라요"):
        edits.edit(lib, objects, args["ids"], Change(artist="새가수"), where=where)
    (left,) = [p for p in (root / "jobs").glob("*.json")]
    assert left.exists()
    assert all(r["mp3_key"] in objects.list() for r in lib.songs())
    lib.edit, lib.change_set = real_edit, real_ask  # type: ignore[method-assign]
    assert edits.recover(lib, objects, where)  # 백업만 남았다
    assert {r["artist"] for r in lib.songs()} == {"새가수"}
    _back_up(lib, objects, backup.DirBucket(root / "hf"), where)
    assert list((root / "jobs").glob("*.json")) == []


def test_undo_sent_twice_reverts_once(
    lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    """응답이 끊겨 되돌리기를 또 보내도 그 앞의 수정까지 되돌아가지 않는다."""
    root = tmp_path / "r"
    args = _start("edit", root, lib, oracle_owner)
    where = edits.Where(root / "jobs", root / "work", lambda _s: None)
    objects = DirObjects(root / "objects")
    edits.edit(lib, objects, args["ids"], Change(album="첫 수정"), where=where)
    second = edits.edit(
        lib, objects, args["ids"], Change(album="둘째 수정"), where=where
    )
    assert not edits.undo(lib, objects, second, where).already
    assert edits.undo(lib, objects, second, where).already
    assert {r["album"] for r in lib.songs()} == {"첫 수정"}


@pytest.mark.parametrize("scenario", ["add", "edit", "replace", "delete", "undo"])
def test_late_commit_after_asking_ends_like_one_go(
    scenario: str, lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    """커밋 답을 잃음 → 다른 세션으로 물으니 "없음" → 그 직후 앞의 커밋이 도착.

    다시 저장하면 규칙(유일 제약)에 걸린다. 그때 한 번 더 물어 저장된 것을 보고
    이어 가야 한 번에 끝낸 것과 같다. 전에는 곡 추가가 "이미 있어요"만 되풀이했고,
    수정·삭제는 저장됐는데 실패라 하고 기록을 지웠다. 진짜 DB 세션 둘로 본다.
    """
    root = tmp_path / "r"
    args = _start(scenario, root, lib, oracle_owner)
    assert _child({**args, "phase": "do"}) == 0
    want = _state(root, lib)
    args = _start(scenario, root, lib, oracle_owner)
    assert _child({**args, "phase": "do", "late": True}) == 0
    events = (root / "late.txt").read_text().splitlines()
    assert events[:3] == [f"{_write(scenario)}: OperationalError", "물음: 없음", "도착"]
    assert _state(root, lib) == want


def _write(scenario: str) -> str:
    return {"replace": "edit"}.get(scenario, scenario)


class Died(BaseException):
    """커밋 직후 프로세스가 죽음(뒷정리 없이)."""


def _dies_after(lib: Library, name: str) -> None:
    real = getattr(lib, name)

    def once(*a: object, **k: object) -> object:
        setattr(lib, name, real)
        real(*a, **k)  # 커밋은 됐다
        raise Died

    setattr(lib, name, once)


def _stale_once(lib: Library, name: str, empty: object) -> None:
    """다시 켠 뒤 첫 물음은 옛 답("없음")을 받는다. 그 뒤로는 참이다."""
    real = getattr(lib, name)

    def once(*a: object, **k: object) -> object:
        setattr(lib, name, real)
        return empty

    setattr(lib, name, once)


def test_resumed_add_refused_asks_again(
    lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    """이어 하기도 결과를 모르는 시도다: 거절을 받으면 다시 물어 이어 간다."""
    from ptah import batch

    root = tmp_path / "r"
    _start("add", root, lib, oracle_owner)
    tools = _tools(lib, root)
    _dies_after(lib, "add")
    with pytest.raises(Died):
        batch.run(_picked(root / "in").plan(), tools)
    (id,) = batch.pending(root / "jobs")
    _stale_once(lib, "tracks_by_mp3", {})
    assert batch.resume(id, tools).step == 7
    got = _state(root, lib)
    assert len(got["db"]["track"]) == 2 and got["records"] == []
    assert got["originals"] == ["없음"]


def test_resumed_edit_refused_asks_again(
    lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    root = tmp_path / "r"
    args = _start("edit", root, lib, oracle_owner)
    where = edits.Where(root / "jobs", root / "work", lambda _s: None)
    objects = DirObjects(root / "objects")
    _dies_after(lib, "edit")
    with pytest.raises(Died):
        edits.edit(lib, objects, args["ids"], Change(artist="새가수"), where=where)
    _stale_once(lib, "change_set", None)
    edits.recover(lib, objects, where)
    rows = lib.songs()
    assert {r["artist"] for r in rows} == {"새가수"}
    assert all(r["mp3_key"] in objects.list() for r in rows)  # 새 mp3를 지우지 않았다
    assert len(list((root / "jobs").glob("*.json"))) == 1  # 백업을 기다린다
