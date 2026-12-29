"""7단계(원본 지우기)의 찌꺼기 시험(ADR-0014).

맥에서는 저장소의 ``.tmp/``에 exFAT 디스크 이미지를 만들어 붙이고, 지어낸 파일로 본다.
exFAT에서는 맥이 ``._<파일>``과 ``._<폴더>``를 스스로 만든다(SSD와 같다).
사용자의 SSD는 쓰지 않는다. CI(리눅스)는 같은 파일 모양을 손으로 만든 폴더로 본다.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import unicodedata
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fakes import JPEG, mp3, picked

from ptah import batch, jobs


def nfc(text: str) -> str:
    """exFAT은 이름을 NFD로 보인다. 견줄 때는 한 모양으로."""
    return unicodedata.normalize("NFC", text)


REPO_TMP = Path(__file__).parents[2] / ".tmp"
CAN_IMAGE = sys.platform == "darwin" and shutil.which("hdiutil") is not None


@pytest.fixture(params=["exfat", "mimic"])
def disk(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[tuple[str, Path]]:
    """지어낸 파일을 둘 디스크의 맨 위."""
    if request.param == "mimic":
        yield "mimic", tmp_path / "disk"
        return
    if not CAN_IMAGE:
        pytest.skip("hdiutil이 없다(맥이 아님)")
    place = REPO_TMP / f"clean-{uuid.uuid4().hex[:8]}"
    place.mkdir(parents=True)
    image, mount = place / "disk.dmg", place / "mnt"
    subprocess.run(
        ["hdiutil", "create", "-size", "16m", "-fs", "ExFAT", "-volname", "PtahTest"]
        + ["-quiet", str(image)],
        check=True,
    )
    subprocess.run(
        ["hdiutil", "attach", "-nobrowse", "-noautoopen", "-quiet"]
        + ["-mountpoint", str(mount), str(image)],
        check=True,
    )
    try:
        yield "exfat", mount
    finally:
        subprocess.run(
            ["hdiutil", "detach", "-force", "-quiet", str(mount)], check=False
        )
        shutil.rmtree(place, ignore_errors=True)


def _write(path: Path, data: bytes, kind: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if kind == "exfat":  # 확장 속성을 쓰면 맥이 ._<파일>을 만든다
        subprocess.run(["xattr", "-w", "com.ptah.test", "1", str(path)], check=True)
    else:  # 같은 모양을 손으로
        path.with_name(f"._{path.name}").write_bytes(b"apple double")


def _songs(top: Path, kind: str) -> Path:
    """디스크 위 「넣을 곡」 폴더에 곡 둘을 중첩 폴더와 한글 이름으로 둔다."""
    root = top / "넣을 곡"
    root.mkdir(parents=True)
    (root / "list.txt").write_text(
        "가을 편지/김 가수//첫 앨범///3:00\n겨울/박 가수//둘째 앨범///2:00\n",
        encoding="utf-8",
    )
    _write(root / "노래" / "1집" / "김 가수-가을 편지.mp3", mp3(180), kind)
    _write(root / "노래" / "2집" / "박 가수-겨울.mp3", mp3(120), kind)
    _write(root / "가사" / "가을 편지.txt", "첫 줄\n둘째 줄".encode(), kind)
    _write(root / "가사" / "겨울.txt", b"", kind)  # 연주곡
    _write(root / "앨범아트" / "첫 앨범.jfif", JPEG, kind)
    _write(root / "앨범아트" / "둘째 앨범.jfif", JPEG + b"2", kind)
    for d in (root / "노래", root / "노래" / "1집", root / "가사"):
        (d / ".DS_Store").write_bytes(b"finder")
    (root / "노래" / "1집" / "._.DS_Store").write_bytes(b"apple double")
    (root / "앨범아트" / "Thumbs.db").write_bytes(b"windows")
    (root / "앨범아트" / "desktop.ini").write_bytes(b"windows")
    (root / "가사" / "._지운 가사.txt").write_bytes(b"apple double")  # 짝을 잃음
    if kind == "mimic":  # exFAT는 폴더의 짝도 스스로 만든다
        for d in [p for p in root.rglob("*") if p.is_dir()] + [root]:
            d.with_name(f"._{d.name}").write_bytes(b"apple double")
    return root


def _state(root: Path, tmp_path: Path) -> tuple[jobs.Work, batch.State, Any]:
    folders = sorted(d for d in root.rglob("*") if d.is_dir())
    plan = picked(root, *folders).plan()
    assert plan.ready, [s.problems for s in plan.bad()]
    none: Any = None  # 7단계는 DB와 버킷을 쓰지 않는다
    tools = batch.Tools(
        none,
        none,
        none,
        none,
        none,
        "",
        jobs_dir=tmp_path / "j",
        work_dir=tmp_path / "w",
    )
    work = jobs.Work("추가-시험", tools.jobs_dir, tools.work_dir).lock()
    state = batch.take(plan, work, tools)
    return work, state, tools


def _left(top: Path) -> list[str]:
    hidden = {".fseventsd", ".Spotlight-V100", ".Trashes"}  # 디스크가 스스로 둔 것
    return sorted(
        str(p.relative_to(top))
        for p in top.rglob("*")
        if p.parts[len(top.parts)] not in hidden
    )


def test_cleans_everything_and_keeps_the_disk_top(disk, tmp_path: Path) -> None:  # noqa: ANN001
    kind, top = disk
    root = _songs(top, kind)
    work, state, tools = _state(root, tmp_path)
    done = batch.clean(work, state, tools)
    work.release()
    assert done.left == [] and done.step == 7
    assert _left(top) == []  # 파일, 짝, 찌꺼기, 빈 폴더, 폴더의 짝까지
    assert top.exists()  # 디스크의 맨 위는 지우지 않는다
    assert list((tmp_path / "j").glob("*.json")) == []


def test_folder_with_another_file_stays(disk, tmp_path: Path) -> None:  # noqa: ANN001
    kind, top = disk
    root = _songs(top, kind)
    (root / "노래" / "1집" / "메모.txt").write_text("사용자의 파일")
    work, state, tools = _state(root, tmp_path)
    (root / "노래" / "1집" / "메모.txt").write_text("사용자의 파일")
    done = batch.clean(work, state, tools)
    work.release()
    assert (root / "노래" / "1집" / "메모.txt").exists()
    assert not (root / "노래" / "1집" / "김 가수-가을 편지.mp3").exists()
    assert done.left == [] and done.step == 7


def test_hidden_only_folder_is_kept_and_reported(disk, tmp_path: Path) -> None:  # noqa: ANN001
    kind, top = disk
    root = _songs(top, kind)
    work, state, tools = _state(root, tmp_path)
    (root / "가사" / ".사용자의 숨은 파일").write_text("x")  # 찌꺼기가 아니다
    done = batch.clean(work, state, tools)
    work.release()
    assert (root / "가사" / ".사용자의 숨은 파일").exists()
    notes = [nfc(m) for m in done.left if "숨은 파일이 남아" in nfc(m)]
    assert notes == [
        nfc(f"{root / '가사'}: 숨은 파일이 남아 폴더를 두었어요(.사용자의 숨은 파일)")
    ]
    assert done.step == 7  # 알릴 것이지 다시 할 일이 아니다


def test_resume_after_a_crash_mid_delete_leaves_no_empty_folder(
    disk, tmp_path: Path
) -> None:  # noqa: ANN001
    kind, top = disk
    root = _songs(top, kind)
    work, state, tools = _state(root, tmp_path)
    # 지우다 꺼짐: 1집의 노래와 그 짝은 지웠고 폴더는 아직
    song = root / "노래" / "1집" / "김 가수-가을 편지.mp3"
    song.unlink()
    song.with_name(f"._{song.name}").unlink(missing_ok=True)
    work.release()
    again = jobs.Work("추가-시험", tools.jobs_dir, tools.work_dir).lock()
    done = batch.clean(again, batch.load("추가-시험", tools.jobs_dir), tools)
    again.release()
    assert done.left == [] and _left(top) == []


def test_unremovable_item_is_named_and_retried(
    disk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # noqa: ANN001
    kind, top = disk
    root = _songs(top, kind)
    work, state, tools = _state(root, tmp_path)
    stuck = root / "가사" / "가을 편지.txt"
    real = batch._remove

    def remove(path: Path) -> None:
        if nfc(str(path)) == nfc(str(stuck)):
            raise PermissionError(13, "Permission denied")
        real(path)

    monkeypatch.setattr(batch, "_remove", remove)
    done = batch.clean(work, state, tools)
    assert [nfc(m) for m in done.left] == [
        nfc(f"{stuck}: 지우지 못했어요(Permission denied)")
    ]  # 남은 것의 이름과 까닭. 짝은 파일과 함께 남는다
    assert done.step != 7  # 끝내지 않고 기록을 둔다
    assert batch.pending(tools.jobs_dir) == [] and jobs.records(tools.jobs_dir) == [
        "추가-시험"
    ]
    monkeypatch.setattr(batch, "_remove", real)  # 다음에 켜면 다시 한다
    done = batch.clean(work, batch.load("추가-시험", tools.jobs_dir), tools)
    work.release()
    assert done.left == [] and done.step == 7 and _left(top) == []


def test_never_deletes_a_mount_point(tmp_path: Path) -> None:
    assert not batch._allowed(Path("/"))
    if CAN_IMAGE:
        assert batch._allowed(tmp_path)  # 보통 폴더는 된다
