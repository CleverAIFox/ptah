"""Cloudflare에 붙는 길. 로컬 Worker(wrangler dev --local)로 본다."""

import io
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fakes import JPEG, mp3

from ptah import cloud
from ptah.cloud import Store, step


def test_reads_and_writes_in_one_batch(store: Store) -> None:
    done = store.run(step("add_keep", word="웬지"), step("keep_words"))
    assert done[0].changes == 1
    assert done[1].rows == [{"word": "웬지"}]


def test_failed_batch_changes_nothing(store: Store) -> None:
    with pytest.raises(cloud.Refused) as e:
        store.run(step("add_keep", word="하나"), step("add_keep", word="하나"))
    assert "UNIQUE" in e.value.detail  # 원문은 기록에만 둔다
    assert "UNIQUE" not in str(e.value)
    assert store.rows("keep_words") == []


def test_bad_value_is_refused_before_d1(store: Store) -> None:
    with pytest.raises(cloud.Refused):
        store.run(step("add_keep", word=" 앞 공백"))


def test_file_round_trip(store: Store, tmp_path) -> None:
    sound = tmp_path / "a.mp3"
    sound.write_bytes(mp3(31))
    put = store.put(sound)
    assert put.key == cloud.sha256_file(sound)
    assert put.mime == "audio/mpeg"
    assert store.put(sound) == put  # 두 번 올려도 하나
    buffer = io.BytesIO()
    assert store.download(put.key, buffer) == sound.stat().st_size
    assert buffer.getvalue() == sound.read_bytes()


def test_not_a_picture_is_refused(store: Store, tmp_path) -> None:
    fake = tmp_path / "a.jpg"
    fake.write_bytes(b"<html>")
    with pytest.raises(cloud.Refused):
        store.put(fake)


def test_usage_counts_files(store: Store) -> None:
    store.put_bytes(JPEG)
    used = store.usage()
    assert used["bytes"] == len(JPEG)
    assert (used["warn"], used["block"]) == (9_000_000_000, 9_800_000_000)


def test_wrong_key_says_so(worker: str) -> None:
    with pytest.raises(cloud.Denied):
        Store(worker, "x" * 40).rows("status")


def test_no_key_says_how_to_add_it(worker: str, monkeypatch) -> None:
    monkeypatch.delenv("PTAH_API_KEY")
    monkeypatch.setattr(cloud, "_keychain", lambda: None)
    with pytest.raises(cloud.Denied, match="just secret set ptah-api-key"):
        Store(worker).rows("status")


def test_no_internet_is_offline() -> None:
    with socket.socket() as s:  # 아무도 듣지 않는 자리
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(cloud.Offline, match="인터넷에 연결되지 않았어요"):
        Store(f"http://127.0.0.1:{port}", "x" * 40).rows("status")


def test_bad_gateway_is_offline() -> None:
    class Down(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.send_response(502)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return None

    server = HTTPServer(("127.0.0.1", 0), Down)
    threading.Thread(target=server.handle_request, daemon=True).start()
    try:
        with pytest.raises(cloud.Offline):
            Store(f"http://127.0.0.1:{server.server_port}", "x" * 40).rows("status")
    finally:
        server.server_close()


def test_download_checks_the_name(worker: str) -> None:
    """받은 내용이 이름(sha256)과 다르면 쓰지 않은 것으로 본다."""

    class Liar(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"other")

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return None

    server = HTTPServer(("127.0.0.1", 0), Liar)
    threading.Thread(target=server.handle_request, daemon=True).start()
    try:
        with pytest.raises(cloud.CloudProblem, match="달라요"):
            Store(f"http://127.0.0.1:{server.server_port}", "x" * 40).download(
                "a" * 64, io.BytesIO()
            )
    finally:
        server.server_close()


def test_no_url_yet(monkeypatch) -> None:
    monkeypatch.delenv("PTAH_URL")
    monkeypatch.setattr(cloud, "URL", "")
    with pytest.raises(cloud.CloudProblem, match="주소"):
        Store("", "x" * 40).rows("status")


def test_says_it_is_ptah() -> None:
    """Cloudflare는 파이썬 기본 이름(Python-urllib)의 요청을 1010으로 막는다.
    실제 Worker에서만 드러나고 로컬 wrangler는 막지 않으므로 보내는 머리를 직접 본다.
    """
    seen: dict[str, str] = {}

    class Look(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen["agent"] = self.headers.get("User-Agent", "")
            body = b'{"bytes": 0, "files": 0, "warn": 1, "block": 2}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return None

    server = HTTPServer(("127.0.0.1", 0), Look)
    threading.Thread(target=server.handle_request, daemon=True).start()
    try:
        Store(f"http://127.0.0.1:{server.server_port}", "x" * 40).usage()
    finally:
        server.server_close()
    assert seen["agent"].startswith("Ptah/")
    assert "python" not in seen["agent"].lower()
