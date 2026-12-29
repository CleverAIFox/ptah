"""맥 앱의 창 쪽 규칙 시험. 창은 띄우지 않는다(pywebview를 부르지 않는다)."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from ptah import app, gemma, server
from ptah.oracle import Offline


def nowhere(_say):
    raise Offline


class FakeJob:
    def __init__(self, command="노래 추가", code=None):
        self.command, self.code = command, code


class FakeView:
    def __init__(self):
        self.destroyed = threading.Event()
        self.scripts = []

    def destroy(self):
        self.destroyed.set()

    def evaluate_js(self, script):
        self.scripts.append(script)


@pytest.fixture
def side():
    w = app.Window()
    w.view = FakeView()  # pyright: ignore[reportAttributeAccessIssue]
    return w


def test_idle_window_closes(side):
    assert side.on_closing() is True


def test_busy_window_asks_first(side):
    side.job = lambda: FakeJob("수정")
    assert side.on_closing() is False
    for _ in range(50):
        if side.view.scripts:
            break
        time.sleep(0.01)
    assert "mp3를 다시 만들고" in side.view.scripts[0]


@pytest.mark.parametrize(
    ("command", "said"),
    [
        ("노래 추가", "노래를 추가하고"),
        ("수정", "mp3를 다시 만들고"),
        ("원래대로", "가사를 되돌리고"),
        ("다운로드", "mp3를 다운로드하고"),
    ],
)
def test_every_job_has_words_for_the_close_question(side, command, said):
    side.job = lambda: FakeJob(command)
    assert said in (side.busy() or "")


def test_finished_job_does_not_ask(side):
    side.job = lambda: FakeJob("수정", code=0)
    assert side.on_closing() is True


def test_cancel_keeps_working(side):
    side.job = lambda: FakeJob()
    side.quit("cancel")
    time.sleep(0.1)
    assert not side.view.destroyed.is_set() and not side.stop.is_set()


def test_close_after_the_job(side):
    job = FakeJob()
    side.job = lambda: job
    side.quit("after")
    time.sleep(0.3)
    assert not side.view.destroyed.is_set()  # 아직 일하는 중
    job.code = 0
    assert side.view.destroyed.wait(2)
    assert side.on_closing() is True


def test_stop_now_stops_between_songs_and_unloads(side, monkeypatch):
    called = []
    monkeypatch.setattr(gemma, "stop_now", lambda: called.append("내림"))
    job = FakeJob()
    side.job = lambda: job
    side.quit("now")
    assert side.stop.is_set() and called == ["내림"]
    job.code = 1  # 명령이 곡 사이에서 멈춘다
    assert side.view.destroyed.wait(2)


def test_only_one_app(tmp_path):
    first = app._lock()
    assert first is not None
    try:
        assert app._lock() is None  # 두 번째로 켜면 창을 앞으로만 가져온다
    finally:
        import os

        os.close(first)
    again = app._lock()
    assert again is not None


def test_stop_now_unloads_only_loaded_models(monkeypatch):
    import io
    import json

    unloaded = []

    def ps(url, timeout):
        body = {"models": [{"name": gemma.MODEL}, {"name": "gemma4:12b"}]}
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(gemma.urllib.request, "urlopen", ps)
    monkeypatch.setattr(gemma, "unload", unloaded.append)
    gemma.stop_now()
    assert unloaded == [
        gemma.MODEL
    ]  # 판정 모델은 올라와 있지 않고, 남의 모델은 건드리지 않는다


# ── 서버의 앱 문


class Recorder:
    def __init__(self):
        self.calls = []

    def quit(self, when):
        self.calls.append(("quit", when))

    def front(self):
        self.calls.append(("front",))

    def update(self):
        return {"now": "1.0.0", "new": None}

    def install(self):
        return {"ok": False, "why": "시험"}


BASE = "http://127.0.0.1:8433"


def test_browser_has_no_app_doors():
    client = TestClient(server.create_app(nowhere, 8433), base_url=BASE)
    assert client.get("/api/app").json() == {"app": False}
    assert client.post("/api/app/quit", json={"when": "now"}).status_code == 404


def test_app_doors_call_the_window():
    w = Recorder()
    client = TestClient(server.create_app(nowhere, 8433, w), base_url=BASE)
    assert client.get("/api/app").json() == {"app": True}
    assert client.post("/api/app/quit", json={"when": "after"}).status_code == 200
    assert client.post("/api/app/front", json={}).status_code == 200
    assert client.post("/api/app/quit", json={"when": "다른 것"}).status_code == 422
    assert w.calls == [("quit", "after"), ("front",)]


def test_app_doors_keep_the_same_guard():
    """다른 출처의 쓰기와 폼 요청은 앱 문에서도 거부한다."""
    w = Recorder()
    client = TestClient(server.create_app(nowhere, 8433, w), base_url=BASE)
    other = client.post(
        "/api/app/quit",
        json={"when": "now"},
        headers={"Origin": "https://evil.example"},
    )
    form = client.post(
        "/api/app/quit",
        content="when=now",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert (other.status_code, form.status_code) == (403, 415)
    assert w.calls == []


# ── 켜질 때 정리, 창에 놓은 파일


def test_close_reasons_are_logged(side, caplog):
    """창이 닫히는 길마다 까닭을 남긴다(저절로 닫힘 보고의 까닭을 찾으려고)."""
    import logging

    caplog.set_level(logging.INFO, "ptah")
    assert side.on_closing() is True
    assert "창 닫힘: 닫기 누름" in caplog.text
    side.job = lambda: FakeJob()
    side.closing = False
    side.quit("now")
    side.job = lambda: None
    assert side.view.destroyed.wait(2)
    assert "화면에서 고른 닫기(now)" in caplog.text


class FakeDocument:
    def __init__(self):
        self.handlers = {}

    def on(self, event, handler):
        self.handlers[event] = handler


def test_dropped_files_go_into_the_basket(tmp_path):
    from types import SimpleNamespace

    from fakes import mp3

    from ptah.ingest import Basket

    (tmp_path / "토끼구름-말랑바위.mp3").write_bytes(mp3(31))
    document = FakeDocument()
    view = SimpleNamespace(dom=SimpleNamespace(document=document))
    basket = Basket()
    app._take_drops(view, basket.add_paths)  # pyright: ignore[reportArgumentType]
    assert document.handlers["dragover"].prevent_default
    drop = document.handlers["drop"]
    assert drop.prevent_default
    version = basket.version
    drop.callback({"dataTransfer": {"files": [{"name": "이름만"}]}})
    assert basket.files == []  # 전체 경로가 없는 것은 넣지 않는다
    path = str(tmp_path / "토끼구름-말랑바위.mp3")
    drop.callback({"dataTransfer": {"files": [{"pywebviewFullPath": path}]}})
    assert [(p.name, p.kind) for p in basket.files] == [
        ("토끼구름-말랑바위.mp3", "mp3")
    ]
    assert basket.version > version


def test_built_screen_is_served_once(tmp_path, monkeypatch):
    """만든 화면(index.html, assets, brand, fonts)을 같은 서버가 준다.

    모르는 주소도 화면이다.
    """
    for folder in ("assets", "brand", "fonts"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "a.txt").write_text(folder, encoding="utf-8")
    (tmp_path / "index.html").write_text("<!doctype html>화면", encoding="utf-8")
    monkeypatch.setattr(server, "SCREEN", tmp_path)
    made = server.create_app(nowhere, 8433)
    client = TestClient(made, base_url=BASE)
    for folder in ("assets", "brand", "fonts"):
        assert client.get(f"/{folder}/a.txt").text == folder
    assert "화면" in client.get("/review").text
    mounts = [getattr(r, "path", "") for r in made.routes]
    assert mounts.count("/assets") == 1 and mounts.count("/{path:path}") == 1
    (tmp_path.parent / "secret.txt").write_text("밖", encoding="utf-8")
    for outside in ("../secret.txt", "..%2fsecret.txt", "%2e%2e/secret.txt"):
        assert "화면" in client.get(f"/{outside}").text  # 화면 폴더 밖은 주지 않는다
