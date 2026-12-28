"""원본이 있는 곳(Cloudflare)에 붙는다. 앱 → Worker 하나 → D1, R2(ADR-0011).

앱은 SQL을 보내지 않는다. Worker에 적힌 문장의 이름과 값만 보낸다
(`worker/src/catalogue.ts`). 여러 문장을 한 번에 보내면 D1이 한 트랜잭션으로 돌린다.
하나라도 실패하면 아무것도 바뀌지 않는다.

열쇠(`ptah-api-key`)는 키체인에서 읽는다. 값을 출력하거나 파일에 쓰지 않는다.
"""

import hashlib
import json
import logging
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

log = logging.getLogger("ptah.cloud")

# Worker 주소. `wrangler deploy`가 알려 준 주소를 적는다.
# 비밀이 아니다(열쇠 없이는 401만 준다)
URL = "https://ptah.aimasterfox.workers.dev"
KEY_NAME = "ptah-api-key"
# Cloudflare는 파이썬 기본 이름(Python-urllib)으로 온 요청을 1010으로 막는다.
# 앱의 이름을 밝힌다
USER_AGENT = "Ptah/1"
SQL_WAIT = 30  # 초
FILE_WAIT = 600
_CHUNK = 1 << 20

OFFLINE = "인터넷에 연결되지 않았어요"
OVER = "보관함이 9.8GB를 넘어요. 넘겨도 되는지 골라 주세요"


class CloudProblem(Exception):
    """원본이 있는 곳에서 일을 하지 못했다. 문장은 화면에 그대로 보여도 된다."""


class Offline(CloudProblem):
    """인터넷이 없거나 Cloudflare에 닿지 않는다."""

    def __init__(self) -> None:
        super().__init__(OFFLINE)


class Denied(CloudProblem):
    """열쇠가 없거나 틀렸다."""


class Refused(CloudProblem):
    """값이 규칙에 맞지 않아 Worker나 D1이 거부했다. 아무것도 바뀌지 않았다.

    `detail`은 기록에만 남기고 화면에는 보이지 않는다.
    """

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


class Over(CloudProblem):
    """R2 사용량이 한도(9.8GB)를 넘는다.

    사용자가 넘겨도 된다고 고르기 전까지 올리지 않는다.
    """


@dataclass(frozen=True)
class Step:
    """Worker에 보낼 문장 하나."""

    name: str
    params: Mapping[str, object]


def step(name: str, **params: object) -> Step:
    """`step("song", track_id=3)`."""
    return Step(name, params)


@dataclass(frozen=True)
class Result:
    """문장 하나의 결과."""

    rows: list[dict[str, Any]]
    changes: int


@dataclass(frozen=True)
class Stored:
    """R2에 있는 파일. 이름은 내용의 sha256이다."""

    key: str
    size: int
    mime: str


def sha256_file(path: Path) -> str:
    """파일 내용의 sha256(소문자 16진수)."""
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _keychain() -> str | None:
    tool = shutil.which("security")
    if tool is None:
        return None
    found = subprocess.run(
        [tool, "find-generic-password", "-s", KEY_NAME, "-w"],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    return found.stdout.rstrip("\n") if found.returncode == 0 else None


class Store:
    """Worker 하나에 붙은 연결."""

    def __init__(self, url: str | None = None, key: str | None = None) -> None:
        self.url = (url or os.environ.get("PTAH_URL") or URL).rstrip("/")
        self._key = key or os.environ.get("PTAH_API_KEY") or _keychain()

    def _open(
        self,
        method: str,
        path: str,
        *,
        body: bytes | BinaryIO | None = None,
        headers: Mapping[str, str] | None = None,
        wait: float = SQL_WAIT,
    ) -> tuple[int, bytes, BinaryIO | None]:
        if not self.url:
            raise CloudProblem("Cloudflare 주소가 아직 없어요. 새 판을 받아 주세요")
        if not self._key:
            raise Denied(
                "열쇠가 없어요. 터미널에서 just secret set ptah-api-key로 넣어 주세요"
            )
        request = urllib.request.Request(  # noqa: S310 - 주소는 https Worker로 정해져 있다
            self.url + path, data=body, method=method
        )
        request.add_header("Authorization", f"Bearer {self._key}")
        request.add_header("User-Agent", USER_AGENT)
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            response = urllib.request.urlopen(request, timeout=wait)  # noqa: S310
        except urllib.error.HTTPError as e:
            return e.code, e.read(), None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            log.warning("Cloudflare에 닿지 않음: %s", e)
            raise Offline() from e
        return response.status, b"", response

    def _json(self, method: str, path: str, **kw: Any) -> Any:
        status, error, response = self._open(method, path, **kw)
        if response is not None:
            with response:
                try:
                    return json.loads(response.read())
                except (OSError, TimeoutError) as e:
                    raise Offline() from e
        self._fail(status, error)
        return None

    def _fail(self, status: int, body: bytes) -> None:
        if status == 401:
            raise Denied("열쇠가 맞지 않아요. 키체인의 ptah-api-key를 확인해 주세요")
        try:
            data = json.loads(body)
        except ValueError:
            data = {}
        kind = data.get("error") if isinstance(data, dict) else None
        detail = str(data.get("detail", "")) if isinstance(data, dict) else ""
        if kind == "over":
            raise Over(OVER)
        if kind in ("refused", "db", "broken"):
            log.info("Cloudflare가 거부함(%s): %s", status, detail)
            raise Refused(
                "같은 곡이 이미 있거나 적은 값이 규칙에 맞지 않아 넣지 않았어요", detail
            )
        if status in (502, 503, 504):
            raise Offline()
        log.error("Cloudflare 응답 %s: %s", status, body[:500])
        raise CloudProblem(
            "Cloudflare가 예상하지 못한 답을 했어요. 잠시 뒤 다시 해 보세요"
        )

    # ── 표

    def run(self, *steps: Step) -> list[Result]:
        """문장들을 한 트랜잭션으로 돌린다.

        하나라도 실패하면 Refused이고 아무것도 바뀌지 않는다.
        """
        body = json.dumps(
            {"steps": [{"name": s.name, "params": dict(s.params)} for s in steps]},
            ensure_ascii=False,
        ).encode()
        data = self._json(
            "POST", "/sql", body=body, headers={"Content-Type": "application/json"}
        )
        return [Result(r["rows"], r["changes"]) for r in data["results"]]

    def rows(self, name: str, **params: object) -> list[dict[str, Any]]:
        """읽기 문장 하나의 줄."""
        return self.run(Step(name, params))[0].rows

    def one(self, name: str, **params: object) -> dict[str, Any] | None:
        """읽기 문장 하나의 첫 줄. 없으면 None."""
        found = self.rows(name, **params)
        return found[0] if found else None

    # ── 파일

    def put(self, path: Path, *, over: bool = False) -> Stored:
        """파일을 R2에 올린다. 이미 있으면 다시 올리지 않는다.

        Worker를 거쳐 그대로 흘려 보낸다. R2가 받은 내용의 sha256을 이름과 견준다.
        """
        key = sha256_file(path)
        if known := self._known(key):
            return known  # 이미 있다. 다시 흘려 보내지 않는다
        size = path.stat().st_size
        headers = {
            "Content-Length": str(size),
            "Content-Type": "application/octet-stream",
        }
        if over:
            headers["X-Ptah-Over"] = "yes"
        with path.open("rb") as f:
            data = self._json(
                "PUT", f"/files/{key}", body=f, headers=headers, wait=FILE_WAIT
            )
        return Stored(data["file_key"], data["size"], data["mime"])

    def put_bytes(self, data: bytes, *, over: bool = False) -> Stored:
        """메모리에 있는 내용을 올린다. 태그를 새로 쓴 mp3처럼 작은 것에 쓴다."""
        key = hashlib.sha256(data).hexdigest()
        if known := self._known(key):
            return known
        headers = {
            "Content-Length": str(len(data)),
            "Content-Type": "application/octet-stream",
        }
        if over:
            headers["X-Ptah-Over"] = "yes"
        found = self._json(
            "PUT", f"/files/{key}", body=data, headers=headers, wait=FILE_WAIT
        )
        return Stored(found["file_key"], found["size"], found["mime"])

    def _known(self, key: str) -> Stored | None:
        row = self.one("file", file_key=key)
        return Stored(row["file_key"], row["size"], row["mime"]) if row else None

    def download(self, key: str, target: BinaryIO) -> int:
        """R2의 파일을 target에 쓰고, 받은 내용의 sha256이 이름과 같은지 본다.

        Returns:
            받은 바이트 수.
        """
        status, error, response = self._open("GET", f"/files/{key}", wait=FILE_WAIT)
        if response is None:
            self._fail(status, error)
            raise AssertionError  # _fail이 늘 던진다
        digest = hashlib.sha256()
        size = 0
        with response:
            try:
                while block := response.read(_CHUNK):
                    digest.update(block)
                    target.write(block)
                    size += len(block)
            except (OSError, TimeoutError) as e:
                raise Offline() from e
        if digest.hexdigest() != key:
            raise CloudProblem("받은 파일이 올린 파일과 달라요. 다시 해 보세요")
        return size

    def get(self, key: str) -> bytes:
        """작은 파일(앨범아트, 한 곡의 mp3)을 메모리로 받는다."""
        import io

        buffer = io.BytesIO()
        self.download(key, buffer)
        return buffer.getvalue()

    def usage(self) -> dict[str, int]:
        """이 보관함의 파일이 R2에서 쓰는 양과 한도."""
        found = self._json("GET", "/usage")
        return {k: int(found[k]) for k in ("bytes", "files", "warn", "block")}

    def cleanup(self) -> dict[str, int]:
        """아무 곡도 가리키지 않은 지 7일이 지난 파일을 지운다. 앱이 켜질 때 부른다."""
        return self._json("POST", "/cleanup", body=b"")


def connect() -> Store:
    """설정대로 붙는다. 시험은 `PTAH_URL`과 `PTAH_API_KEY`로 로컬 Worker를 준다."""
    return Store()
