"""맥 앱. 창과 서버가 한 프로세스에 있다. 창을 닫으면 모두 꺼진다(ADR-0010).

창은 pywebview(WKWebView)로 띄우고, 같은 프로세스 안의 서버(`api.create_app`)를 연다.
서버는 지금처럼 127.0.0.1에서만 받고 같은 보안 검사를 거친다.
이미 켜져 있으면 새로 켜지 않고 켜져 있는 창을 앞으로 가져온다.
원본은 Cloudflare에 있고 이 맥에는 잠금 파일만 둔다(ADR-0011).
"""

import fcntl
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING

from . import cli, cloud, gemma, update
from .api import HOST, PORT, create_app
from .turn import state

if TYPE_CHECKING:
    import webview

    from .ingest import Basket

TITLE = "Ptah"
_DOING = {
    "ingest": "노래를 넣고",
    "words": "가사를 다시 다듬고",
    "lyrics": "가사를 다듬고",
    "finish": "가사를 다듬고 mp3를 만들고",
    "run": "노래를 넣고 다듬고",
    "export": "mp3를 내보내고",
}


def _lock() -> int | None:
    """한 번에 앱 하나. 이미 켜져 있으면 None. 프로세스가 죽으면 맥이 잠금을 푼다."""
    path = state() / "app.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def _ask_front(port: int) -> bool:
    """켜져 있는 앱에게 창을 앞으로 가져오라고 한다. 같은 출처의 JSON 요청이다."""
    base = f"http://{HOST}:{port}"
    request = urllib.request.Request(
        base + "/api/app/front",
        b"{}",
        {"Content-Type": "application/json", "Origin": base},
    )
    try:
        with urllib.request.urlopen(request, timeout=5):
            return True
    except urllib.error.URLError, TimeoutError:
        return False


class Window:
    """서버가 부르는 창 쪽 일. `api.Window`를 따른다."""

    def __init__(self) -> None:
        self.view: webview.Window | None = None
        self.job = lambda: None  # 서버를 만든 뒤 app.state.job으로 바꾼다
        self.closing = False

    def busy(self) -> str | None:
        """하던 일이 있으면 무엇을 하고 있는지."""
        job = self.job()
        if job is None or job.code is not None:
            return None
        return _DOING.get(job.command, "일을 하")

    def quit(self, when: str) -> None:
        """after: 끝나면 끈다. now: 곡 사이에서 바로 멈추고 끈다. cancel: 그대로."""
        if when == "cancel":
            return
        if when == "now":
            cli.STOP.set()
            gemma.stop_now()  # 다듬던 모델을 내리면 그 곡의 요청이 바로 끝난다
        threading.Thread(target=self._close_after, args=(when,), daemon=True).start()

    def _close_after(self, when: str) -> None:
        deadline = time.monotonic() + (30 if when == "now" else 24 * 3600)
        while self.busy() and time.monotonic() < deadline:
            time.sleep(0.2)
        self.closing = True
        if self.view is not None:
            self.view.destroy()

    def front(self) -> None:
        """창을 앞으로. 맥의 Dock 아이콘을 다시 눌러도 같은 일이 된다."""
        if self.view is None:
            return
        self.view.restore()
        self.view.show()
        if sys.platform != "darwin":  # 앱은 맥에서만 돈다. 리눅스 CI의 형 검사용
            return
        import AppKit
        from PyObjCTools import AppHelper

        app = AppKit.NSApplication.sharedApplication()  # pyright: ignore[reportAttributeAccessIssue]
        AppHelper.callAfter(app.activateIgnoringOtherApps_, True)

    def update(self) -> dict[str, object]:
        """새 판이 있는지 GitHub 릴리스에 묻는다. 인터넷이 없으면 조용히 없다고 한다."""
        return update.check()

    def install(self) -> dict[str, object]:
        """사용자가 누르면 새 판으로 바꾼다. 실패하면 옛 앱이 그대로다."""
        return update.install()

    def on_closing(self) -> bool:
        """닫기를 눌렀을 때. 일하는 중이면 닫지 않고 화면에서 묻는다."""
        if self.closing or self.busy() is None:
            return True
        doing = self.busy()
        said = json.dumps(doing, ensure_ascii=False)
        script = f"window.ptahAskClose && window.ptahAskClose({said})"
        view = self.view
        if view is not None:
            threading.Thread(
                target=view.evaluate_js, args=(script,), daemon=True
            ).start()
        return False


def _serve(app: object, port: int) -> object:
    import uvicorn

    config = uvicorn.Config(app, host=HOST, port=port, log_level="warning")  # type: ignore[arg-type]
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.monotonic() + 30
    while not server.started:
        if time.monotonic() > deadline:
            raise SystemExit("화면 서버가 켜지지 않았습니다")
        time.sleep(0.02)
    return server


def _keep_log() -> Path:
    """오류의 원문을 남기는 곳. 화면에는 보내지 않는다. 최근 1MB씩 세 개를 둔다."""
    import logging
    import logging.handlers

    folder = Path.home() / "Library" / "Logs" / "Ptah"
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "ptah.log"
    handler = logging.handlers.RotatingFileHandler(
        file, maxBytes=1_000_000, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    root = logging.getLogger("ptah")
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    return file


def main(port: int = PORT) -> int:
    """앱을 켠다. 창을 닫으면 돌아온다."""
    import webview

    started = time.monotonic()
    _keep_log()
    lock = _lock()
    if lock is None:
        _ask_front(port)
        return 0
    threading.Thread(target=_cleanup, daemon=True).start()
    window_side = Window()
    app = create_app(port, window_side)
    window_side.job = app.state.job
    server = _serve(app, port)
    view = webview.create_window(
        TITLE,
        f"http://{HOST}:{port}/",
        width=1180,
        height=820,
        min_size=(720, 520),
        text_select=True,
    )
    if view is None:
        raise SystemExit("창을 만들지 못했습니다")
    window_side.view = view
    view.events.closing += window_side.on_closing
    view.events.loaded += lambda: _say_ready(started)
    view.events.loaded += lambda: _take_drops(view, app.state.basket)
    webview.start(private_mode=False)
    server.should_exit = True  # type: ignore[attr-defined]
    if window_side.busy():
        gemma.stop_now()
    os.close(lock)
    # 남은 일 실(thread)과 함께 프로세스를 끝낸다. 곡은 묶음마다 이미 저장했다
    os._exit(0)


def _cleanup() -> None:
    """아무 곡도 가리키지 않은 지 7일이 지난 파일을 지운다.

    인터넷이 없으면 다음에 켤 때 한다.
    """
    import logging

    try:
        gone = cloud.connect().cleanup()
    except cloud.CloudProblem as e:
        logging.getLogger("ptah.app").info("파일 정리를 다음에 함: %s", e)
        return
    logging.getLogger("ptah.app").info("파일 정리: %s", gone)


def _take_drops(view: webview.Window, basket: Basket) -> None:
    """창에 놓은 파일의 전체 경로를 넣기 바구니에 넣는다. 화면은 계획을 다시 읽는다."""
    from webview.dom import DOMEventHandler

    def dropped(event: dict[str, object]) -> None:
        files = event.get("dataTransfer", {})
        found = files.get("files", []) if isinstance(files, dict) else []
        paths = [
            Path(f["pywebviewFullPath"]) for f in found if "pywebviewFullPath" in f
        ]
        if paths:
            basket.add_paths(paths)

    def nothing(_event: dict[str, object]) -> None:
        return None

    document = view.dom.document
    document.on("dragover", DOMEventHandler(nothing, prevent_default=True))
    document.on("drop", DOMEventHandler(dropped, prevent_default=True))


def _say_ready(started: float) -> None:
    print(f"창이 떴다 {time.monotonic() - started:.2f}초", flush=True)
