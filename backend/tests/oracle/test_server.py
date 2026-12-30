"""화면 서버. 진짜 DB(시험 컨테이너)와 폴더 저장소로 끝에서 끝까지 본다."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fakes import picked, spelling
from fastapi.testclient import TestClient

from ptah import backup, batch, edits, jobs, server
from ptah.context import Context
from ptah.library import Library
from ptah.objects import DirObjects
from ptah.oracle import Offline

from .test_batch import folder  # noqa: F401 - 픽스처
from .test_edits import made
from .test_library import lib  # noqa: F401 - 픽스처

__all__ = ["folder", "lib"]
BASE = "http://127.0.0.1:8433"
JSON = {"content-type": "application/json"}


def wait(
    client: TestClient, ready: Callable[[dict], bool], what: str = "status"
) -> dict:
    got: dict = {}
    for _ in range(300):
        got = client.get("/api/jobs/current" if what == "job" else "/api/status").json()
        if got and ready(got):
            return got
        time.sleep(0.02)
    raise AssertionError(got)


@pytest.fixture
def parts(lib: Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    monkeypatch.setattr(jobs, "STATE", tmp_path / "state")
    objects = DirObjects(tmp_path / "objects")
    bucket = backup.DirBucket(tmp_path / "hf")
    ctx = Context(lib, objects, bucket, quiet=0.05)
    return ctx, tmp_path


def client_for(parts, **over) -> TestClient:  # noqa: ANN001
    ctx, tmp_path = parts

    def tools(c: Context, job: server.Job) -> batch.Tools:
        return batch.Tools(
            c.lib,
            c.objects,
            c.bucket,
            spelling(("웬지", "왠지")),
            lambda *_: "맞음",
            "시험 모델",
            job.progress,
            lambda _s: None,
        )

    values = {
        "open_context": lambda say: (say("보관함을 깨우는 중이에요", 0.5), ctx)[1],
        "tools": tools,
        "where": edits.Where(tmp_path / "jobs", tmp_path / "work", lambda _s: None),
        **over,
    }
    client = TestClient(server.create_app(**values), base_url=BASE)  # type: ignore[arg-type]
    wait(client, lambda s: s["state"] != "opening")
    return client


def test_offline_is_not_an_empty_library(parts) -> None:  # noqa: ANN001
    def nowhere(_say):  # noqa: ANN001, ANN202
        raise Offline

    c = client_for(parts, open_context=nowhere)
    assert c.get("/api/status").json()["state"] == "offline"
    got = c.get("/api/songs")
    assert (
        got.status_code == 503 and got.json()["detail"] == "인터넷에 연결되지 않았어요"
    )


def _dropped() -> Exception:
    """풀의 연결이 이미 끊겼을 때 Library가 내는 오류(실제 Wi-Fi 시험의 모양)."""
    import oracledb

    try:
        try:
            raise oracledb.DatabaseError(
                "DPY-4011: the database or network closed the connection"
            )
        except oracledb.DatabaseError:
            raise oracledb.InterfaceError("DPY-1001: not connected to database")  # noqa: B904
    except oracledb.InterfaceError as e:
        return e


def test_a_dropped_connection_reads_as_offline(parts, monkeypatch) -> None:  # noqa: ANN001
    ctx, _ = parts
    c = client_for(parts)

    def drop(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise _dropped()

    monkeypatch.setattr(ctx.lib, "status", drop)
    got = c.get("/api/status")
    assert got.status_code == 503 and got.json()["offline"] is True
    monkeypatch.setattr(server.edits, "edit", drop)
    c.post("/api/edit", json={"ids": [1], "artist": "을"})
    job = wait(c, lambda j: j["code"] is not None, "job")
    assert job["code"] == 1 and job["message"] == "인터넷에 연결되지 않았어요"


def test_waking_state_is_shown(parts) -> None:  # noqa: ANN001
    ctx, _ = parts
    gate = {"go": False}

    def slow(say):  # noqa: ANN001, ANN202
        say("보관함을 깨우는 중이에요", 0.3)
        while not gate["go"]:
            time.sleep(0.01)
        return ctx

    app = server.create_app(
        slow, where=edits.Where(parts[1] / "jobs", parts[1] / "work")
    )
    c = TestClient(app, base_url=BASE)
    s = wait(c, lambda s: s["state"] == "waking")
    assert s["text"] == "보관함을 깨우는 중이에요" and s["done"] == 0.3
    assert c.get("/api/songs").status_code == 503
    gate["go"] = True
    wait(c, lambda s: s["state"] == "ready")
    assert c.get("/api/songs").json() == []


def test_songs_art_and_ranged_play(parts) -> None:  # noqa: ANN001
    ctx, tmp_path = parts
    [a] = ctx.lib.add([made(ctx.objects, tmp_path, "가", "갑")])
    c = client_for(parts)
    [s] = c.get("/api/songs").json()
    assert s["id"] == a and s["title"] == "가" and "lyrics" not in s
    art = c.get(s["art"])
    assert art.status_code == 200 and art.headers["cache-control"] == "no-store"
    assert art.content.startswith(b"\xff\xd8")
    whole = c.get(f"/api/play/{a}")
    assert whole.status_code == 200 and whole.headers["accept-ranges"] == "bytes"
    part = c.get(f"/api/play/{a}", headers={"range": "bytes=10-19"})
    assert part.status_code == 206 and part.content == whole.content[10:20]
    size = len(whole.content)
    assert part.headers["content-range"] == f"bytes 10-19/{size}"
    tail = c.get(f"/api/play/{a}", headers={"range": "bytes=-5"})
    assert tail.content == whole.content[-5:]
    assert (
        c.get(f"/api/play/{a}", headers={"range": f"bytes={size}-"}).status_code == 416
    )
    assert c.get(f"/api/play/{a}", headers={"range": "bytes=x"}).status_code == 416


def test_delete_undo_and_playlists(parts) -> None:  # noqa: ANN001
    ctx, tmp_path = parts
    a, b = ctx.lib.add(
        [made(ctx.objects, tmp_path, t, "갑") for t in ("가", "나")],
    )
    c = client_for(parts)
    p = c.post("/api/playlists", json={"name": " 출근길 "}).json()["id"]
    c.post(f"/api/playlists/{p}/tracks", json={"ids": [b, a]})
    c.post(f"/api/playlists/{p}/name", json={"name": "퇴근길"})
    assert c.get("/api/playlists").json() == [
        {"id": p, "name": "퇴근길", "tracks": [b, a]}
    ]
    assert c.post("/api/delete", json={"ids": [a]}).status_code == 200
    assert [s["id"] for s in c.get("/api/songs").json()] == [b]
    undo = c.get("/api/status").json()["undo"]
    assert undo["kind"] == "삭제"
    assert c.post("/api/undo", json={"id": undo["id"]}).json()["songs"] == 1
    again = c.post("/api/undo", json={"id": undo["id"]}).json()  # 두 번 눌러도 한 번
    assert again["already"] is True and again["songs"] == 0
    assert {s["id"] for s in c.get("/api/songs").json()} == {a, b}
    c.post(f"/api/playlists/{p}/delete", json={})
    assert c.get("/api/playlists").json() == []
    # 잇단 변경은 조용해진 뒤 한 번 백업한다
    wait(c, lambda s: s["backup"]["pending"] is False and s["backup"]["last"])
    assert backup.read(ctx.bucket)


def test_edit_job_and_preview(parts) -> None:  # noqa: ANN001
    ctx, tmp_path = parts
    a, b = ctx.lib.add(
        [made(ctx.objects, tmp_path, t, "갑") for t in ("가", "나")],
    )
    c = client_for(parts)
    c.post("/api/edit", json={"ids": [a, b], "artist": "을", "album": ""})
    job = wait(c, lambda j: j["code"] is not None, "job")
    assert job["code"] == 0 and job["message"] == "2곡을 수정했어요"
    assert {s["artist"] for s in c.get("/api/songs").json()} == {"을"}
    assert {s["album"] for s in c.get("/api/songs").json()} == {
        "앨범"
    }  # 빈 칸은 그대로
    bad = c.post("/api/edit", json={"ids": [a], "art": "R0lGODlh"})  # GIF
    assert bad.status_code == 400 and "JPEG나 PNG" in bad.json()["detail"]


def test_mp3_swap_through_the_edit_window(parts) -> None:  # noqa: ANN001
    """수정 창이 열린 동안 놓은 mp3는 그 창의 칸으로, 닫히면 넣기 바구니로 간다."""
    from fakes import mp3 as fake_mp3

    ctx, tmp_path = parts
    a, b = ctx.lib.add([made(ctx.objects, tmp_path, t, "갑") for t in ("가", "나")])
    c = client_for(parts)
    app: Any = c.app
    new = tmp_path / "pick" / "새 녹음.mp3"
    new.parent.mkdir()
    new.write_bytes(fake_mp3(180, take=3))
    c.post("/api/edit/drop", json={"edit": True})
    app.state.dropped([new])
    chosen = c.get("/api/edit/mp3").json()
    assert chosen["name"] == "새 녹음.mp3" and round(chosen["seconds"]) == 180
    assert app.state.basket.files == []  # 넣기 바구니로 가지 않았다
    two = c.post("/api/edit", json={"ids": [a, b], "mp3": True})
    assert two.status_code == 400 and "한 곡씩" in two.json()["detail"]
    c.post("/api/edit", json={"ids": [a], "mp3": True})
    job = wait(c, lambda j: j["code"] is not None, "job")
    assert job["code"] == 0, job
    row = ctx.lib.song(a)
    assert row is not None and row["sound_sha256"] != ctx.lib.song(b)["sound_sha256"]
    assert not new.exists()  # 백업과 대조 뒤 고른 파일을 지웠다
    assert c.get("/api/edit/mp3").json() is None
    c.post("/api/edit/drop", json={"edit": False})
    other = tmp_path / "pick" / "넣을 곡.mp3"
    other.write_bytes(fake_mp3(120))
    app.state.dropped([other])
    assert [f.name for f in app.state.basket.files] == ["넣을 곡.mp3"]


def test_batch_through_the_server(parts, folder: Path) -> None:  # noqa: ANN001, F811
    c = client_for(parts)
    app_basket = c.app.state.basket  # type: ignore[attr-defined]
    app_basket.add_paths(sorted(p for p in folder.iterdir() if p.is_file()))
    assert picked(folder).plan().ready
    assert c.post("/api/batch", json={}).json() == {"command": "노래 추가"}
    job = wait(c, lambda j: j["code"] is not None, "job")
    assert job["code"] == 0, job
    assert job["message"] == "새 곡 3곡을 추가했어요" and job["step"] == 7
    assert job["parts"] == [
        {
            "name": "새 곡",
            "ok": True,
            "message": "새 곡 3곡을 추가했어요",
            "problems": [],
        }
    ]
    assert len(c.get("/api/songs").json()) == 3
    assert c.get("/api/status").json()["pending"] == []
    assert [p for p in folder.iterdir() if p.suffix == ".mp3"] == []  # 대조 뒤 지웠다


def test_other_hosts_and_pages_are_refused(parts) -> None:  # noqa: ANN001
    c = client_for(parts)
    assert (
        TestClient(c.app, base_url="http://evil:8433").get("/api/songs").status_code
        == 421
    )
    got = c.post("/api/delete", json={"ids": [1]}, headers={"origin": "http://evil"})
    assert got.status_code == 403
    assert c.post("/api/delete", content=b"ids=1").status_code == 415
