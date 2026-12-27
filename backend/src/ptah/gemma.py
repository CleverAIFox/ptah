"""로컬 Ollama의 모델을 부른다. Gemma는 고치고 gpt-oss는 판정한다."""

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager, suppress

from .judge import PROMPT, SCHEMA, Judge, question, verdict
from .polish import Ask

URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("PTAH_MODEL", "gemma4:12b-it-qat")
JUDGE = os.environ.get("PTAH_JUDGE", "gpt-oss:20b")


class ModelOff(Exception):
    """모델 서버에 닿지 못했다. 켜고 다시 돌리면 이어서 한다."""


def _is_on() -> bool:
    try:
        with urllib.request.urlopen(URL + "/api/version", timeout=2):
            return True
    except urllib.error.URLError, TimeoutError:
        return False


@contextmanager
def serving(wait: float = 30) -> Iterator[None]:
    """서버가 꺼져 있으면 쓰는 동안만 켠다. 이미 켜져 있으면 건드리지 않는다."""
    if _is_on():
        yield
        return
    if not shutil.which("ollama"):
        raise ModelOff("ollama가 없습니다. dotfiles에서 brew bundle을 먼저 하세요")
    server = subprocess.Popen(
        ["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    _started.append(server)
    try:
        deadline = time.monotonic() + wait
        while not _is_on():
            if server.poll() is not None or time.monotonic() > deadline:
                raise ModelOff("ollama serve가 켜지지 않습니다")
            time.sleep(0.2)
        yield
    finally:
        server.terminate()
        server.wait(timeout=30)
        _started.remove(server)


_started: list[subprocess.Popen[bytes]] = []  # serving이 켠 ollama serve


def stop_now() -> None:
    """앱을 지금 끌 때 부른다. 쓰던 모델을 내리고, ptah가 켠 Ollama 서버만 끈다.

    다른 프로그램이 켜 둔 Ollama 서버와 그 모델(maat)은 건드리지 않는다.
    """
    try:
        with urllib.request.urlopen(URL + "/api/ps", timeout=5) as response:
            loaded = {m["name"] for m in json.load(response).get("models", [])}
    except urllib.error.URLError, TimeoutError, ValueError:
        loaded = set()
    for model in {MODEL, JUDGE} & loaded:  # 올라와 있지 않은 모델은 부르지 않는다
        with suppress(ModelOff):
            unload(model)
    for server in list(_started):
        server.terminate()
        server.wait(timeout=30)


def _post(path: str, body: dict[str, object], timeout: float) -> dict[str, object]:
    request = urllib.request.Request(
        URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        detail = e.read().decode()[:200]
        if e.code == 404:
            detail += f" (받기: ollama pull {body['model']})"
        raise ModelOff(f"Ollama 오류 {e.code}: {detail}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise ModelOff(f"Ollama에 연결하지 못했습니다({URL}): {e}") from e


def _chat(body: dict[str, object], timeout: float) -> str:
    reply = _post("/api/chat", {"stream": False, **body}, timeout)
    # 문맥이 모자라 잘린 답을 온전한 답으로 받지 않는다
    if reply.get("done_reason") != "stop":
        raise ModelOff(f"답이 끝까지 오지 않았습니다: {reply.get('done_reason')}")
    message = reply["message"]
    assert isinstance(message, dict)
    return str(message["content"])


def ask_gemma(timeout: float = 600) -> Ask:
    """지시문과 가사를 주면 답을 돌려주는 함수를 만든다."""

    def ask(prompt: str, text: str) -> str:
        return _chat(
            {
                "model": MODEL,
                "think": False,
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": text},
                ],
                "options": {"temperature": 0, "num_ctx": 8192},
            },
            timeout,
        )

    return ask


def ask_judge(timeout: float = 600) -> Judge:
    """고친 말 하나를 주면 맞음, 틀림, 모름 중 하나를 돌려주는 함수를 만든다."""

    def judge(before: str, after: str, line: str) -> str:
        return verdict(
            _chat(
                {
                    "model": JUDGE,
                    "think": "low",
                    "format": SCHEMA,
                    "messages": [
                        {"role": "system", "content": PROMPT},
                        {"role": "user", "content": question(before, after, line)},
                    ],
                    "options": {"temperature": 0, "num_ctx": 8192},
                },
                timeout,
            )
        )

    return judge


def unload(model: str) -> None:
    """모델을 메모리에서 내린다. 24GB 맥에 두 모델을 같이 올리지 않는다."""
    _post("/api/generate", {"model": model, "keep_alive": 0}, 60)
