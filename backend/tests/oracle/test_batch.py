"""곡 넣기 일곱 단계. 지어낸 곡으로 단계마다 일부러 깨 본다.

원본 파일은 대조가 맞은 뒤에만 지워지고, 반쪽 곡은 남지 않아야 한다.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest
from fakes import picked, spelling

from ptah import backup, batch
from ptah.library import Library
from ptah.objects import DirObjects, ObjectProblem

from .test_library import lib  # noqa: F401 - 픽스처

__all__ = ["lib"]


def judge_all(verdict: str) -> Callable[[str, str, str], str]:
    return lambda _before, _after, _line: verdict


@pytest.fixture
def folder(tmp_path: Path, box) -> Path:  # noqa: ANN001 - conftest의 box
    """노래 셋: 보통 곡, 틀린 맞춤법이 있는 곡, 연주곡."""
    box(
        line="가곡/갑가수//가 앨범///4:23",
        mp3_name="갑가수-가곡",
        text="가곡",
        art="가 앨범",
        words="첫 줄\n둘째 줄",
    )
    box(
        line="나곡/을가수//나 앨범///3:00",
        mp3_name="을가수-나곡",
        sec=180,
        text="나곡",
        art="나 앨범",
        words="웬지 좋아\n그래",
    )
    box(
        line="다곡/병가수//다 앨범///2:00",
        mp3_name="병가수-다곡",
        sec=120,
        text="다곡",
        words="",
        art="다 앨범",
    )  # 연주곡은 빈 가사 파일
    return tmp_path


def tools(lib: Library, tmp_path: Path, **over: object) -> batch.Tools:
    values: dict[str, object] = {
        "lib": lib,
        "objects": DirObjects(tmp_path / "objects"),
        "bucket": backup.DirBucket(tmp_path / "hf"),
        "ask": spelling(("웬지", "왠지")),
        "judge": judge_all("맞음"),
        "model": "시험 모델",
        "sleep": lambda _s: None,
        "jobs_dir": tmp_path / "jobs",
        "work_dir": tmp_path / "work",
        **over,
    }
    return batch.Tools(**values)  # type: ignore[arg-type]


def inputs(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file())


def plan(folder: Path):  # noqa: ANN201
    found = picked(folder).plan()
    assert found.ready, [s.problems for s in found.bad()]
    return found


def test_all_seven_steps(lib: Library, folder: Path, tmp_path: Path) -> None:
    (folder / "._갑가수-가곡.mp3").write_bytes(
        b"apple double"
    )  # macOS가 외장 디스크에 남기는 짝
    root = tmp_path / "work"
    t = tools(lib, tmp_path)
    seen: list[int] = []
    t.progress = lambda step, *_: seen.append(step)
    the_plan = plan(folder)
    state = batch.run(the_plan, t)
    assert sorted(set(seen)) == [1, 2, 3, 4, 5, 6, 7]
    assert state.left == []
    assert not folder.exists() or inputs(folder) == []  # 고른 파일과 짝을 지웠다
    assert list(root.iterdir()) == []  # 작업 폴더도 남지 않는다
    assert list((tmp_path / "jobs").iterdir()) == []  # 진행 기록도
    songs = {r["title"]: r for r in lib.songs()}
    assert set(songs) == {"가곡", "나곡", "다곡"}
    na = lib.song(songs["나곡"]["track_id"])
    assert na is not None and na["lyrics"].startswith("왠지")  # 고친 맞춤법
    assert lib.edits_of(songs["나곡"]["track_id"])[0]["verdict"] == "맞음"
    da = lib.song(songs["다곡"]["track_id"])
    assert da is not None and da["lyrics"] is None  # 연주곡
    got = backup.read(t.bucket)
    assert len(got.tables["track"]) == 3
    assert len(t.objects.list()) == 3


def test_check_failure_saves_nothing(lib: Library, tmp_path: Path, box) -> None:  # noqa: ANN001
    folder = box(line="가곡/갑가수//가 앨범///4:23", sec=200)  # 길이가 다르다
    root = tmp_path / "work"
    with pytest.raises(batch.BatchProblem) as e:
        batch.run(picked(folder).plan(), tools(lib, tmp_path))
    assert e.value.step == 2
    assert lib.songs() == [] and inputs(folder)
    assert not root.exists() or list(root.iterdir()) == []
    assert list((tmp_path / "jobs").iterdir()) == []


def test_converting_past_the_length_rule_stops_before_saving(
    lib: Library,
    tmp_path: Path,
    box,  # noqa: ANN001
) -> None:
    from test_resample import song, written

    from ptah import resample
    from ptah.ingest import mp3_seconds

    folder = box(
        line="가곡/갑가수//가 앨범///0:31", mp3_name=None, text="가곡", art="가 앨범"
    )
    pick = written(folder / "갑가수-가곡.mp3", song(31.99), 44100)
    assert mp3_seconds(pick) - 31 < 1  # 고를 때는 1초 규칙 안
    probe = tmp_path.parent / f"{tmp_path.name}-probe"
    probe.mkdir()
    converted = resample.prepared(pick, probe)
    assert mp3_seconds(converted) - 31 >= 1  # 맞추면 넘는다
    with pytest.raises(batch.BatchProblem, match="48kHz로 맞추면") as e:
        batch.run(plan(folder), tools(lib, tmp_path))
    assert e.value.step == 3  # 저장(4단계) 전에 멈춘다
    assert lib.songs() == [] and pick.exists()


def test_upload_failure_cancels_the_batch(
    lib: Library, folder: Path, tmp_path: Path
) -> None:
    objects = DirObjects(tmp_path / "objects")
    real_put = objects.put
    calls = {"n": 0}

    def put(key: str, path: Path) -> int:
        calls["n"] += 1
        if calls["n"] >= 2:  # 두 번째부터 계속 끊김(다시 해도 안 됨)
            raise ObjectProblem("Object Storage에 닿지 않아요")
        return real_put(key, path)

    objects.put = put  # type: ignore[method-assign]
    before = inputs(folder)
    with pytest.raises(batch.BatchProblem) as e:
        batch.run(plan(folder), tools(lib, tmp_path, objects=objects))
    assert e.value.step == 4
    assert lib.songs() == []  # 반쪽 곡이 없다
    assert objects.list() == {}  # 올린 첫 mp3도 치웠다
    assert inputs(folder) == before  # 원본은 그대로


def test_one_upload_blip_is_retried(lib: Library, folder: Path, tmp_path: Path) -> None:
    objects = DirObjects(tmp_path / "objects")
    real_put = objects.put
    calls = {"n": 0}

    def put(key: str, path: Path) -> int:
        calls["n"] += 1
        if calls["n"] == 2:  # 한 번만 끊김
            raise ObjectProblem("Object Storage에 닿지 않아요")
        return real_put(key, path)

    objects.put = put  # type: ignore[method-assign]
    state = batch.run(plan(folder), tools(lib, tmp_path, objects=objects))
    assert state.step == 7 and len(lib.songs()) == 3


def test_backup_failure_keeps_originals_and_resumes(
    lib: Library, folder: Path, tmp_path: Path
) -> None:
    bucket = backup.DirBucket(tmp_path / "hf")
    real = bucket.put
    bucket.put = lambda items: (_ for _ in ()).throw(OSError("허깅페이스에 닿지 않음"))  # type: ignore[method-assign]
    jobs_dir = tmp_path / "jobs"
    before = inputs(folder)
    with pytest.raises(batch.BatchProblem) as e:
        batch.run(plan(folder), tools(lib, tmp_path, bucket=bucket))
    assert e.value.step == 5
    assert len(lib.songs()) == 3 and inputs(folder) == before
    (work,) = batch.pending(jobs_dir)
    with pytest.raises(batch.BatchProblem, match="계속해야"):
        batch.abandon(work, tools(lib, tmp_path))
    bucket.put = real  # type: ignore[method-assign]
    state = batch.resume(work, tools(lib, tmp_path, bucket=bucket))
    assert state.step == 7 and batch.pending(jobs_dir) == []
    assert inputs(folder) == []


def test_mismatch_keeps_originals(lib: Library, folder: Path, tmp_path: Path) -> None:
    objects = DirObjects(tmp_path / "objects")
    t = tools(lib, tmp_path, objects=objects)

    def tamper(step: int, *_: object) -> None:
        if step == 6:  # 백업까지 마친 뒤 다시 받은 mp3가 다르다
            objects.get = lambda key: b"broken"  # type: ignore[method-assign]

    t.progress = tamper
    before = inputs(folder)
    with pytest.raises(batch.BatchProblem) as e:
        batch.run(plan(folder), t)
    assert e.value.step == 6
    assert any("오라클에서 mp3" in p or "오라클의 mp3" in p for p in e.value.problems)
    assert inputs(folder) == before


def test_force_quit_in_processing_then_resume(
    lib: Library, folder: Path, tmp_path: Path
) -> None:
    calls = {"n": 0}
    fixer = spelling(("웬지", "왠지"))

    def ask(prompt: str, text: str) -> str:
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt  # 두 번째 곡에서 강제 종료
        return fixer(prompt, text)

    jobs_dir = tmp_path / "jobs"
    with pytest.raises(KeyboardInterrupt):
        batch.run(plan(folder), tools(lib, tmp_path, ask=ask))
    assert lib.songs() == []
    (work,) = batch.pending(jobs_dir)
    state = batch.load(work, jobs_dir)
    assert state.step == 1 and len(state.made) >= 1  # 한 곡은 만들어 두었다
    done = batch.resume(work, tools(lib, tmp_path))
    assert done.step == 7 and len(lib.songs()) == 3


def test_abandon_before_save_cleans_up(
    lib: Library, folder: Path, tmp_path: Path
) -> None:
    jobs_dir = tmp_path / "jobs"
    ask = lambda prompt, text: (_ for _ in ()).throw(KeyboardInterrupt())  # noqa: E731
    with pytest.raises(KeyboardInterrupt):
        batch.run(plan(folder), tools(lib, tmp_path, ask=ask))
    (work,) = batch.pending(jobs_dir)
    batch.abandon(work, tools(lib, tmp_path))
    assert batch.pending(jobs_dir) == [] and inputs(folder)


def test_changed_file_is_kept_and_reported(
    lib: Library, folder: Path, tmp_path: Path
) -> None:
    t = tools(lib, tmp_path)
    target = folder / "가곡.txt"

    def touch(step: int, *_: object) -> None:
        if step == 6 and target.exists():
            target.write_text("고른 뒤 바뀐 가사")

    t.progress = touch
    state = batch.run(plan(folder), t)
    assert [p for p in state.left if "바뀌어" in p] == [
        f"{target}: 고른 뒤 바뀌어 두었어요"
    ]
    assert target.exists() and inputs(folder) == [target]


def test_never_deletes_protected_folders() -> None:
    home = Path.home()
    for p in (
        Path("/"),
        home,
        home / "Downloads",
        home / "Desktop",
        home / "Documents",
    ):
        assert not batch._allowed(p)
    volumes = (
        [Path("/Volumes") / n for n in os.listdir("/Volumes")]
        if Path("/Volumes").exists()
        else []
    )
    for v in volumes:
        assert not batch._allowed(v)  # 디스크의 맨 위
