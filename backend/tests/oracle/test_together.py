"""새 곡과 mp3 바꾸기를 한 폴더에서 한 번에 넣는 시험(ADR-0015). 지어낸 곡만 쓴다."""

from __future__ import annotations

from pathlib import Path

import pytest
from fakes import JPEG, mp3, picked

from ptah import batch, classify, edits, jobs, together
from ptah.library import Library

from .test_batch import tools
from .test_library import lib  # noqa: F401 - 픽스처

__all__ = ["lib"]


def _song(folder: Path, title: str, artist: str, album: str, words: str) -> str:
    (folder / f"{artist}-{title}.mp3").write_bytes(mp3(180))
    (folder / f"{title}.txt").write_text(words, encoding="utf-8")
    (folder / f"{album}.jfif").write_bytes(JPEG + album.encode())
    return f"{title}/{artist}//{album}///3:00"


@pytest.fixture
def seeded(lib: Library, tmp_path: Path) -> tuple[Library, batch.Tools, int]:
    """보관함에 곡 하나(맞춤법을 고친 가사). 그 곡을 돌려준다."""
    seed = tmp_path / "먼저"
    seed.mkdir()
    line = _song(seed, "가", "갑", "옛 앨범", "웬지 좋아\n그래")
    (seed / "노래.txt").write_text(line + "\n", encoding="utf-8")
    t = tools(lib, tmp_path)
    batch.run(picked(seed).plan(), t)
    (track,) = [r["track_id"] for r in lib.songs()]
    return lib, t, track


def _folder(tmp_path: Path) -> Path:
    """새 곡 둘과, 목록에 없는 바꿀 mp3 하나(앱이 내려받은 이름)."""
    d = tmp_path / "넣을 곡"
    d.mkdir()
    lines = [
        _song(d, "하나", "을", "새 앨범", "첫 줄"),
        _song(d, "둘", "병", "새 앨범 둘", "둘째"),
    ]
    (d / "노래.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (d / "갑-가.mp3").write_bytes(mp3(180, take=9))  # 소리를 고친 판
    (d / "._갑-가.mp3").write_bytes(b"apple double")
    (d / ".DS_Store").write_bytes(b"finder")
    return d


def _sorted(lib: Library, d: Path, tmp_path: Path) -> classify.Sorted:
    listen = tmp_path / "listen"
    listen.mkdir(exist_ok=True)
    shelf = classify.Shelf.read(lib.songs(), lib.aliases())
    return classify.sort(
        picked(d).plan(), shelf, classify.Answers(), classify.Ears(lambda: listen)
    )


def _run(done: classify.Sorted, d: Path, t: batch.Tools) -> together.Record:
    kept = [Path(f.path) for f in done.left if f.path]
    plan = classify.batch_plan(picked(d).plan(), done)
    return together.run(plan, done.swaps, t, done.aliases, kept)


def test_new_songs_and_swap_both_finish_and_the_folder_goes(seeded, tmp_path) -> None:  # noqa: ANN001
    lib, t, track = seeded
    before = lib.song(track)
    assert before is not None
    edits_before = lib.edits_of(track)
    d = _folder(tmp_path)
    done = _sorted(lib, d, tmp_path)
    assert done.ready and classify.counted(done.rows) == "새 곡 2 · mp3 바꾸기 1"
    record = _run(done, d, t)
    assert record.batch_state == record.parts[0].state == together.DONE
    assert together.summary(record)[0] == "새 곡 2곡을 추가했어요 · mp3 1개를 바꿨어요"
    assert record.left == []
    assert not d.exists()  # 찌꺼기와 빈 폴더까지 지웠다
    assert list((tmp_path / "jobs").iterdir()) == []
    assert sorted(r["title"] for r in lib.songs()) == ["가", "둘", "하나"]
    after = lib.song(track)
    assert after is not None
    assert after["sound_sha256"] != before["sound_sha256"]  # 소리만 바뀌었다
    for k in ("title", "artist", "album", "album_id", "lyrics", "lyrics_raw"):
        assert after[k] == before[k], k
    assert after["lyrics"].startswith("왠지")  # 고친 가사가 그대로
    assert lib.edits_of(track) == edits_before
    last = lib.last_change()
    assert last is not None
    lib.undo(last["change_set_id"])  # 되돌리면 옛 소리로
    back = lib.song(track)
    assert back is not None and back["sound_sha256"] == before["sound_sha256"]


def test_failed_new_songs_still_let_the_swap_finish(seeded, tmp_path) -> None:  # noqa: ANN001
    lib, t, track = seeded
    d = _folder(tmp_path)
    done = _sorted(lib, d, tmp_path)
    (d / "병-둘.mp3").unlink()  # 고른 뒤에 사라짐: 1단계에서 멈춘다
    record = _run(done, d, t)
    assert record.batch_state == together.FAILED
    assert record.parts[0].state == together.DONE
    assert sorted(r["title"] for r in lib.songs()) == ["가"]  # 새 곡은 하나도 없다
    assert not (d / "갑-가.mp3").exists()  # 바꾼 mp3는 지웠다
    assert (d / "하나.txt").exists() and (d / "둘.txt").exists()  # 새 곡 원본은 그대로
    message, parts = together.summary(record)
    assert [p["ok"] for p in parts] == [False, True] and "mp3 1개를 바꿨어요" in message


def test_failed_swap_still_lets_the_new_songs_finish(seeded, tmp_path) -> None:  # noqa: ANN001
    lib, t, track = seeded
    before = lib.song(track)
    d = _folder(tmp_path)
    done = _sorted(lib, d, tmp_path)
    (d / "갑-가.mp3").write_bytes(b"not an mp3")  # 고른 뒤에 망가짐
    record = _run(done, d, t)
    assert record.batch_state == together.DONE
    assert record.parts[0].state == together.FAILED
    assert sorted(r["title"] for r in lib.songs()) == ["가", "둘", "하나"]
    assert lib.song(track) == before  # 바꾸지 않았다
    assert (d / "갑-가.mp3").exists()  # 바꾸지 못한 파일은 지우지 않는다
    (why,) = together.problems(record)
    assert why.startswith(record.parts[0].label)


def test_same_sound_is_left_out_and_not_deleted(seeded, tmp_path) -> None:  # noqa: ANN001
    lib, t, track = seeded
    d = tmp_path / "같은 소리"
    d.mkdir()
    line = _song(d, "하나", "을", "새 앨범", "첫 줄")
    (d / "노래.txt").write_text(line + "\n", encoding="utf-8")
    (d / "갑-가.mp3").write_bytes(mp3(180))  # 보관함과 같은 소리
    done = _sorted(lib, d, tmp_path)
    assert [r.kind for r in done.rows if r.kind == "same"] == ["same"]
    assert done.ready and not done.swaps
    record = _run(done, d, t)
    assert record.batch_state == together.DONE and not record.parts
    assert (d / "갑-가.mp3").exists()
    assert any(together.KEPT in x for x in record.left)


def test_swap_alone_needs_no_local_model(seeded, tmp_path) -> None:  # noqa: ANN001
    lib, t, track = seeded
    d = tmp_path / "바꾸기만"
    d.mkdir()
    (d / "갑-가.mp3").write_bytes(mp3(180, take=4))
    done = _sorted(lib, d, tmp_path)
    assert not done.new and len(done.swaps) == 1 and done.ready

    def no_model(*_a: object) -> str:
        raise AssertionError("바꾸기만 할 때는 모델을 부르지 않는다")

    t.ask = no_model
    t.judge = no_model
    record = _run(done, d, t)
    assert record.batch is None and record.parts[0].state == together.DONE
    assert not d.exists()


def test_resume_finishes_a_swap_interrupted_before_it_began(seeded, tmp_path) -> None:  # noqa: ANN001
    lib, t, track = seeded
    d = tmp_path / "끊김"
    d.mkdir()
    (d / "갑-가.mp3").write_bytes(mp3(180, take=4))
    done = _sorted(lib, d, tmp_path)
    calls = {"n": 0}
    real = edits.edit

    def stop_once(*a, **k):  # noqa: ANN002, ANN003, ANN202
        calls["n"] += 1
        raise KeyboardInterrupt

    edits.edit = stop_once  # type: ignore[assignment]
    try:
        with pytest.raises(KeyboardInterrupt):
            _run(done, d, t)
    finally:
        edits.edit = real  # type: ignore[assignment]
    (id,) = together.pending(t.jobs_dir)
    record = together.resume(id, t)
    assert record.parts[0].state == together.DONE and calls["n"] == 1
    assert together.pending(t.jobs_dir) == [] and not d.exists()


# ── 디스크가 빠진 채 켜기(됐는지는 파일이 아니라 DB로 정한다)
@pytest.fixture
def ssd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """`Volumes/SSD`와 빼 둘 자리. 빼기는 SSD 폴더를 옮기는 것이다."""
    root = tmp_path / "Volumes"
    (root / "SSD").mkdir(parents=True)
    monkeypatch.setenv("PTAH_VOLUMES", str(root))
    return root / "SSD", tmp_path / "빼 둔 SSD"


def _swap_only(ssd: Path) -> Path:
    d = ssd / "바꾸기"
    d.mkdir()
    (d / "갑-가.mp3").write_bytes(mp3(180, take=4))
    return d


def _new_only(ssd: Path) -> Path:
    d = ssd / "새 곡"
    d.mkdir()
    lines = [
        _song(d, "하나", "을", "새 앨범", "첫 줄"),
        _song(d, "둘", "병", "새 앨범 둘", "둘째"),
    ]
    (d / "노래.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return d


def _crash_once(monkeypatch: pytest.MonkeyPatch, owner: object, name: str) -> None:
    """`owner.name`을 처음 부를 때 프로세스가 꺼진 것처럼 멈춘다."""
    real = getattr(owner, name)
    calls = {"n": 0}

    def stop(*a: object, **k: object) -> object:
        calls["n"] += 1
        if calls["n"] == 1:
            raise KeyboardInterrupt
        return real(*a, **k)

    monkeypatch.setattr(owner, name, stop)


def test_unplugged_before_the_swap_was_saved_waits(  # noqa: ANN001
    seeded, tmp_path, ssd, monkeypatch
) -> None:
    lib, t, track = seeded
    disk, away = ssd
    before = lib.song(track)
    assert before is not None
    d = _swap_only(disk)
    done = _sorted(lib, d, tmp_path)
    _crash_once(monkeypatch, edits, "edit")  # 바꾸기를 시작하기 전에 꺼진다
    with pytest.raises(KeyboardInterrupt):
        _run(done, d, t)
    disk.rename(away)  # 디스크가 빠진 채 켠다
    (id,) = together.pending(t.jobs_dir)
    record = together.resume(id, t)
    assert record.parts[0].state == together.HELD
    assert record.parts[0].message == jobs.PLUG_IN
    assert together.summary(record)[0] == "mp3 0개를 바꿨어요, 1개는 기다려요"
    assert together.pending(t.jobs_dir) == [id]  # 기록을 둔다
    assert lib.song(track) == before
    away.rename(disk)  # 다시 꽂고 켠다
    record = together.resume(id, t)
    assert record.parts[0].state == together.DONE
    assert together.summary(record)[0] == "mp3 1개를 바꿨어요"
    after = lib.song(track)
    assert after is not None and after["sound_sha256"] != before["sound_sha256"]
    assert together.pending(t.jobs_dir) == [] and not d.exists()


def test_unplugged_after_the_swap_was_saved_deletes_on_return(  # noqa: ANN001
    seeded, tmp_path, ssd, monkeypatch
) -> None:
    lib, t, track = seeded
    disk, away = ssd
    d = _swap_only(disk)
    done = _sorted(lib, d, tmp_path)
    _crash_once(monkeypatch, batch, "_remove")  # 저장, 백업, 대조 뒤 지우다 꺼진다
    with pytest.raises(KeyboardInterrupt):
        _run(done, d, t)
    saved = lib.song(track)
    disk.rename(away)
    (id,) = together.pending(t.jobs_dir)
    record = together.resume(id, t)
    assert record.parts[0].state == together.HELD
    assert record.parts[0].message == jobs.PLUG_IN
    assert together.pending(t.jobs_dir) == [id]
    away.rename(disk)
    assert (d / "갑-가.mp3").exists()  # 꽂으니 원본이 남아 있다: 지워야 한다
    record = together.resume(id, t)
    assert record.parts[0].state == together.DONE
    assert lib.song(track) == saved  # 다시 바꾸지 않았다
    assert not d.exists() and together.pending(t.jobs_dir) == []


def test_unplugged_new_songs_not_saved_are_not_called_added(  # noqa: ANN001
    seeded, tmp_path, ssd, monkeypatch
) -> None:
    lib, t, _track = seeded
    disk, away = ssd
    d = _new_only(disk)
    done = _sorted(lib, d, tmp_path)
    _crash_once(monkeypatch, batch, "resume")  # 묶음을 시작하자마자 꺼진다
    with pytest.raises(KeyboardInterrupt):
        _run(done, d, t)
    (batch_id,) = batch.pending(t.jobs_dir)
    batch.abandon(batch_id, t)  # 묶음의 기록이 없어진다(저장한 곡은 없다)
    disk.rename(away)
    (id,) = together.pending(t.jobs_dir)
    record = together.resume(id, t)
    assert record.batch_state == together.HELD
    assert record.batch_message == jobs.PLUG_IN
    assert "추가했어요" not in together.summary(record)[0]
    away.rename(disk)
    record = together.resume(id, t)
    assert record.batch_state == together.FAILED
    assert record.batch_message == "새 곡을 추가하지 못했어요. 원본은 그대로예요"
    assert sorted(r["title"] for r in lib.songs()) == ["가"]
    assert (d / "하나.txt").exists()


def test_unplugged_after_new_songs_were_saved_cleans_on_return(  # noqa: ANN001
    seeded, tmp_path, ssd, monkeypatch
) -> None:
    lib, t, _track = seeded
    disk, away = ssd
    d = _new_only(disk)
    done = _sorted(lib, d, tmp_path)
    _crash_once(monkeypatch, batch, "_remove")  # 저장, 백업, 대조 뒤 지우다 꺼진다
    with pytest.raises(KeyboardInterrupt):
        _run(done, d, t)
    disk.rename(away)
    (batch_id,) = batch.pending(t.jobs_dir)
    state = batch.resume(batch_id, t)  # 앱이 켤 때 묶음을 잇는다
    assert any(jobs.PLUG_IN in x for x in state.left)
    assert batch.pending(t.jobs_dir) == [batch_id]  # 기록을 둔다
    (id,) = together.pending(t.jobs_dir)
    record = together.resume(id, t)
    assert record.batch_state == together.STARTED
    away.rename(disk)
    batch.resume(batch_id, t)
    record = together.resume(id, t)
    assert record.batch_state == together.DONE and record.songs == 2
    assert together.summary(record)[0] == "새 곡 2곡을 추가했어요"
    assert sorted(r["title"] for r in lib.songs()) == ["가", "둘", "하나"]
    assert not d.exists() and together.pending(t.jobs_dir) == []


def test_db_unreachable_on_resume_says_not_yet_known(  # noqa: ANN001
    seeded, tmp_path, ssd, monkeypatch
) -> None:
    lib, t, _track = seeded
    disk, _away = ssd
    d = _swap_only(disk)
    done = _sorted(lib, d, tmp_path)
    _crash_once(monkeypatch, edits, "edit")
    with pytest.raises(KeyboardInterrupt):
        _run(done, d, t)

    def offline(_id: int) -> None:
        raise ConnectionError

    monkeypatch.setattr(lib, "song", offline)
    (id,) = together.pending(t.jobs_dir)
    record = together.resume(id, t)
    assert record.parts[0].state == together.HELD
    assert record.parts[0].message == together.UNSURE
    assert together.pending(t.jobs_dir) == [id]
