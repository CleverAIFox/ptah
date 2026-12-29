"""시험이 쓰는 가짜 파일과 로컬 Worker. 실제 음원, 가사, 앨범아트는 넣지 않는다.

Cloudflare에는 붙지 않는다. `wrangler dev --local`이 이 맥 안에서 D1과 R2를 흉내 낸다.
시험 모음 하나에 Worker 하나를 켜고, 저장소를 쓰는 시험마다 비우고 시작한다.
"""

import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from fakes import JPEG, mp3

from ptah import gemma, jobs

WORKER = Path(__file__).parents[2] / "worker"
TEST_KEY = "not-a-secret-test-key-aaaaaaaaaaaaaaaaaaaa"  # 시험용. 진짜 열쇠가 아니다


@pytest.fixture(autouse=True)
def own_state(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
):
    """모든 시험이 저마다의 잠금 파일 자리를 쓴다.

    진짜 Cloudflare와 열쇠, 맥의 모델은 쓰지 않는다.
    """
    state = tmp_path_factory.mktemp("mac")
    monkeypatch.setenv("PTAH_STATE", str(state))
    # 진행 기록과 작업 폴더도 시험마다 따로(맥의 Application Support, Caches를 안 씀)
    monkeypatch.setattr(jobs, "STATE", state)
    monkeypatch.setattr(jobs, "JOBS", state / "jobs")
    monkeypatch.setattr(jobs, "WORK", tmp_path_factory.mktemp("work"))
    monkeypatch.setenv("PTAH_URL", "http://127.0.0.1:9")  # 쓰는 시험은 store가 바꾼다
    monkeypatch.setenv("PTAH_API_KEY", TEST_KEY)
    # 맥의 Ollama는 다른 일과 함께 쓴다. 시험은 모델을 돌리지 않고 닿지 않는 자리를 본다
    monkeypatch.setattr(gemma, "URL", "http://127.0.0.1:9")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _pnpm(*args: str, **kw: object) -> subprocess.CompletedProcess[str]:
    tool = shutil.which("pnpm")
    if tool is None:
        pytest.fail("pnpm이 없습니다. mise install로 node와 pnpm을 까세요")
    return subprocess.run([tool, *args], cwd=WORKER, text=True, check=False, **kw)  # type: ignore[call-overload]


@pytest.fixture(scope="session")
def worker(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """로컬 Worker의 주소. 처음 한 번 켜고 시험이 다 끝나면 끈다."""
    if not (WORKER / "node_modules" / ".bin" / "wrangler").exists():
        # python.yml(템플릿)은 node 단계가 없다. 잠금 파일대로만 깐다
        done = _pnpm("install", "--frozen-lockfile", capture_output=True)
        if done.returncode:
            pytest.fail(f"worker 의존성을 깔지 못했습니다:\n{done.stderr[-2000:]}")
    data = tmp_path_factory.mktemp("cloudflare")
    env = {**os.environ, "WRANGLER_SEND_METRICS": "false", "CI": "1"}
    migrate = _pnpm(
        "exec",
        "wrangler",
        "d1",
        "migrations",
        "apply",
        "ptah",
        "--local",
        "--persist-to",
        str(data),
        capture_output=True,
        env=env,
    )
    if migrate.returncode:
        pytest.fail(
            f"표를 만들지 못했습니다:\n{migrate.stdout[-2000:]}{migrate.stderr[-2000:]}"
        )
    port = _free_port()
    log = (data / "wrangler.log").open("w")
    tool = shutil.which("pnpm")
    assert tool is not None
    server = subprocess.Popen(
        [
            tool,
            "exec",
            "wrangler",
            "dev",
            "--local",
            "--ip",
            "127.0.0.1",
            "--port",
            str(port),
            "--persist-to",
            str(data),
            "--var",
            f"PTAH_API_KEY:{TEST_KEY}",
            "--var",
            "PTAH_TEST:1",
            "--show-interactive-dev-session=false",
        ],
        cwd=WORKER,
        stdout=log,
        stderr=subprocess.STDOUT,
        env=env,
        start_new_session=True,
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 90
    while True:
        try:
            urllib.request.urlopen(url + "/usage", timeout=2)  # noqa: S310 - 로컬 시험 주소
        except urllib.error.HTTPError:
            break  # 401: 켜졌다
        except OSError:
            if server.poll() is not None or time.monotonic() > deadline:
                log.close()
                pytest.fail(
                    "로컬 Worker가 켜지지 않았습니다:\n"
                    + (data / "wrangler.log").read_text()[-3000:]
                )
            time.sleep(0.3)
    try:
        yield url
    finally:
        os.killpg(server.pid, 15)
        server.wait(timeout=20)
        log.close()


def _reset(worker: str) -> None:
    request = urllib.request.Request(
        worker + "/test/reset",
        data=b"",
        method="POST",
        headers={"Authorization": f"Bearer {TEST_KEY}"},
    )
    with urllib.request.urlopen(request, timeout=30):  # noqa: S310 - 로컬 시험 주소
        pass


@pytest.fixture
def reset(worker: str):
    """로컬 저장소를 다시 비운다. 한 시험 안에서 두 길을 견줄 때 쓴다."""
    return lambda: _reset(worker)


@pytest.fixture
def store(worker: str, monkeypatch: pytest.MonkeyPatch):
    """비어 있는 로컬 저장소에 붙은 연결."""
    from ptah import cloud

    _reset(worker)
    monkeypatch.setenv("PTAH_URL", worker)
    return cloud.Store(worker, TEST_KEY)


@pytest.fixture
def box(tmp_path: Path):
    """가짜 파일 한 벌을 만든다.

    폴더 이름은 아무것이나 된다(폴더 이름에 기대지 않는다).
    """
    (tmp_path / "list.txt").write_text("", encoding="utf-8")

    def add(
        line="말랑/Tokki//말랑 - Single///4:23",
        mp3_name="Tokki-말랑",
        sec=263,
        text="말랑",
        art="말랑 - Single",
        words="첫 줄\n둘째 줄",
        image=JPEG,
    ):
        with (tmp_path / "list.txt").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        if mp3_name:
            (tmp_path / f"{mp3_name}.mp3").write_bytes(mp3(sec))
        if text:
            (tmp_path / f"{text}.txt").write_text(words, encoding="utf-8")
        if art:
            (tmp_path / f"{art}.jfif").write_bytes(image)
        return tmp_path

    return add
