"""맥 앱의 창 쪽 규칙 시험. 창은 띄우지 않는다(pywebview를 부르지 않는다)."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from ptah import api, app, cli, gemma


class FakeJob:
    def __init__(self, stage="lyrics", code=None):
        self.stage, self.code = stage, code


class FakeView:
    def __init__(self):
        self.destroyed = threading.Event()
        self.scripts = []

    def destroy(self):
        self.destroyed.set()

    def evaluate_js(self, script):
        self.scripts.append(script)


@pytest.fixture
def side(monkeypatch):
    monkeypatch.setattr(cli, "STOP", threading.Event())
    w = app.Window()
    w.view = FakeView()  # pyright: ignore[reportAttributeAccessIssue]
    return w


def test_idle_window_closes(side):
    assert side.on_closing() is True


def test_busy_window_asks_first(side):
    side.job = lambda: FakeJob("lyrics")
    assert side.on_closing() is False
    for _ in range(50):
        if side.view.scripts:
            break
        time.sleep(0.01)
    assert "가사를 다듬고" in side.view.scripts[0]


def test_finished_job_does_not_ask(side):
    side.job = lambda: FakeJob("mp3", code=0)
    assert side.on_closing() is True


def test_cancel_keeps_working(side):
    side.job = lambda: FakeJob()
    side.quit("cancel")
    time.sleep(0.1)
    assert not side.view.destroyed.is_set() and not cli.STOP.is_set()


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
    assert cli.STOP.is_set() and called == ["내림"]
    job.code = 1  # 명령이 곡 사이에서 멈춘다
    assert side.view.destroyed.wait(2)


def test_stop_flag_stops_the_command_loop(monkeypatch):
    monkeypatch.setattr(cli, "STOP", threading.Event())
    cli.STOP.set()
    with pytest.raises(KeyboardInterrupt):
        cli._stop_here()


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
    client = TestClient(api.create_app(8433), base_url=BASE)
    assert client.get("/api/app").json() == {"app": False}
    assert client.post("/api/app/quit", json={"when": "now"}).status_code == 404


def test_app_doors_call_the_window():
    w = Recorder()
    client = TestClient(api.create_app(8433, w), base_url=BASE)
    assert client.get("/api/app").json() == {"app": True}
    assert client.post("/api/app/quit", json={"when": "after"}).status_code == 200
    assert client.post("/api/app/front", json={}).status_code == 200
    assert client.post("/api/app/quit", json={"when": "다른 것"}).status_code == 422
    assert w.calls == [("quit", "after"), ("front",)]


def test_app_doors_keep_the_same_guard():
    """다른 출처의 쓰기와 폼 요청은 앱 문에서도 거부한다."""
    w = Recorder()
    client = TestClient(api.create_app(8433, w), base_url=BASE)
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
