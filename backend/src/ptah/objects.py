"""완성된 mp3를 두는 곳(Object Storage)(ADR-0013).

객체 이름은 ``mp3/<내용의 sha256>``이다. 곡 이름은 쓰지 않는다.
같은 내용은 한 번만 둔다.
열쇠와 계정 식별자는 키체인에서 읽는다. 값을 출력하거나 파일, 명령 인자에 남기지 않는다.
요청 수를 센다(무료는 한 달 5만 번). `requests`로 잰다.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from . import keychain

PREFIX = "mp3/"
_CHUNK = 1 << 20
CONFIG_NAME = (
    "ptah-oci-config"  # 계정 식별자(JSON). 비밀은 아니지만 저장소에 두지 않는다
)
KEY_NAME = "ptah-oci-api-key"  # 앱 사용자의 API 서명 열쇠(PEM을 base64 한 줄로)


class ObjectProblem(Exception):
    """파일을 두거나 읽지 못했다. 문장은 화면에 그대로 보여도 된다."""


@dataclass(frozen=True)
class Ranged:
    """범위 요청의 답. 재생이 206으로 그대로 넘긴다."""

    status: int  # 200 또는 206
    size: int  # 파일 전체 크기
    start: int
    end: int  # 포함
    body: Iterator[bytes]

    @property
    def length(self) -> int:
        """이번에 보내는 바이트 수."""
        return self.end - self.start + 1


class Objects(Protocol):
    """mp3를 두는 곳."""

    requests: int
    list_requests: int

    def put(self, key: str, path: Path) -> int:
        """파일을 올린다. 내용의 sha256이 `key`와 같아야 한다. 크기를 돌려준다."""
        ...

    def get(self, key: str) -> bytes:
        """파일 전체. 받은 내용의 sha256을 이름과 견준다."""
        ...

    def download(self, key: str, target: Path) -> int:
        """파일을 target에 받는다. sha256을 이름과 견준다. 크기를 돌려준다."""
        ...

    def ranged(self, key: str, start: int | None, end: int | None) -> Ranged:
        """파일의 일부. `start`가 없으면 전체다."""
        ...

    def delete(self, keys: list[str]) -> None:
        """파일을 지운다. 없는 것은 넘어간다."""
        ...

    def list(self) -> dict[str, int]:
        """있는 파일과 크기."""
        ...

    def list_times(self) -> dict[str, tuple[int, float]]:
        """있는 파일과 (크기, 만든 때의 유닉스 초)."""
        ...

    def abort_uploads(self, older_than: float) -> int:
        """`older_than`초보다 오래된 덜 끝난 나눠 올리기를 치운다. 치운 수."""
        ...


def sha256_file(path: Path) -> str:
    """파일 내용의 sha256(소문자 16진수)."""
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _check_key(key: str) -> None:
    if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ObjectProblem("파일 이름이 sha256이 아니에요")


def _range(size: int, start: int | None, end: int | None) -> tuple[int, int, int]:
    if start is None:
        return 200, 0, size - 1
    if start >= size or start < 0:
        raise ObjectProblem("요청한 범위가 파일 밖이에요")
    last = size - 1 if end is None else min(end, size - 1)
    if last < start:
        raise ObjectProblem("요청한 범위가 파일 밖이에요")
    return 206, start, last


class DirObjects:
    """폴더 하나. 시험에서 쓴다."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.requests = 0
        self.list_requests = 0
        root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        _check_key(key)
        return self.root / key

    def put(self, key: str, path: Path) -> int:
        """파일을 올린다(Objects.put)."""
        self.requests += 1
        if sha256_file(path) != key:
            raise ObjectProblem("올릴 파일의 지문이 이름과 달라요")
        target = self._path(key)
        part = target.with_suffix(".part")
        shutil.copyfile(path, part)
        part.replace(target)
        return target.stat().st_size

    def get(self, key: str) -> bytes:
        """파일 전체(Objects.get)."""
        self.requests += 1
        try:
            data = self._path(key).read_bytes()
        except FileNotFoundError:
            raise ObjectProblem("파일이 없어요") from None
        if hashlib.sha256(data).hexdigest() != key:
            raise ObjectProblem("받은 파일이 올린 파일과 달라요")
        return data

    def download(self, key: str, target: Path) -> int:
        """파일을 받는다(Objects.download)."""
        data = self.get(key)
        target.write_bytes(data)
        return len(data)

    def ranged(self, key: str, start: int | None, end: int | None) -> Ranged:
        """파일의 일부(Objects.ranged)."""
        self.requests += 1
        path = self._path(key)
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            raise ObjectProblem("파일이 없어요") from None
        status, first, last = _range(size, start, end)

        def body() -> Iterator[bytes]:
            with path.open("rb") as f:
                f.seek(first)
                left = last - first + 1
                while left > 0 and (block := f.read(min(_CHUNK, left))):
                    left -= len(block)
                    yield block

        return Ranged(status, size, first, last, body())

    def delete(self, keys: list[str]) -> None:
        """파일을 지운다(Objects.delete)."""
        for key in keys:
            self.requests += 1
            self._path(key).unlink(missing_ok=True)

    def list(self) -> dict[str, int]:
        """있는 파일과 크기(Objects.list)."""
        return {k: size for k, (size, _) in self.list_times().items()}

    def list_times(self) -> dict[str, tuple[int, float]]:
        """있는 파일과 크기, 만든 때(Objects.list_times)."""
        self.requests += 1
        self.list_requests += 1
        out: dict[str, tuple[int, float]] = {}
        for p in self.root.iterdir():
            if p.is_file() and len(p.name) == 64:
                st = p.stat()
                out[p.name] = (st.st_size, st.st_mtime)
        return out

    def abort_uploads(self, older_than: float) -> int:
        """덜 끝난 올리기(.part)를 치운다(Objects.abort_uploads)."""
        now, n = time.time(), 0
        for p in self.root.glob("*.part"):
            if now - p.stat().st_mtime > older_than:
                p.unlink(missing_ok=True)
                n += 1
        return n


def oci_config() -> dict[str, Any]:
    """앱 사용자의 OCI 설정. 계정 식별자와 열쇠는 키체인에서 읽는다.

    Raises:
        ObjectProblem: 키체인에 없다.
    """
    raw = os.environ.get("PTAH_OCI_CONFIG") or keychain.read(CONFIG_NAME)
    key = os.environ.get("PTAH_OCI_KEY") or keychain.read(KEY_NAME)
    if not raw or not key:
        raise ObjectProblem(
            "오라클 연결 정보가 없어요. 터미널에서 just ptah oracle-setup을 해 주세요"
        )
    found = json.loads(base64.b64decode(raw))  # 키체인에는 JSON을 base64로 둔다
    found["key_content"] = base64.b64decode(key).decode()
    return found


class OciObjects:
    """오라클 Object Storage의 비공개 버킷 하나."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        import oci

        self._config = config or oci_config()
        sdk = {
            k: self._config[k]
            for k in ("user", "tenancy", "fingerprint", "region", "key_content")
        }
        oci.config.validate_config(sdk)
        self._client = oci.object_storage.ObjectStorageClient(sdk)
        self._ns = self._config["namespace"]
        self._bucket = self._config["bucket"]
        self.requests = 0
        self.list_requests = 0  # 무료 한도(달마다 요청 5만 번)를 재려고 따로 센다

    def _error(self, e: Exception) -> ObjectProblem:
        import oci

        if isinstance(e, oci.exceptions.ServiceError):
            if e.status == 404:
                return ObjectProblem("파일이 없어요")
            if e.status in (401, 403):
                return ObjectProblem("Object Storage가 열쇠를 받지 않아요")
            return ObjectProblem(f"Object Storage가 거부했어요({e.status})")
        return ObjectProblem("Object Storage에 닿지 않아요")

    def put(self, key: str, path: Path) -> int:
        """파일을 올린다(Objects.put)."""
        _check_key(key)
        digest_md5 = hashlib.md5(usedforsecurity=False)
        digest = hashlib.sha256()
        with path.open("rb") as f:
            while block := f.read(_CHUNK):
                digest.update(block)
                digest_md5.update(block)
        if digest.hexdigest() != key:
            raise ObjectProblem("올릴 파일의 지문이 이름과 달라요")
        size = path.stat().st_size
        self.requests += 1
        try:
            with path.open("rb") as f:
                # Content-MD5가 다르면 Object Storage가 받지 않는다
                self._client.put_object(
                    self._ns,
                    self._bucket,
                    PREFIX + key,
                    f,
                    content_length=size,
                    content_md5=base64.b64encode(digest_md5.digest()).decode(),
                    content_type="audio/mpeg",
                )
        except Exception as e:
            raise self._error(e) from e
        return size

    def _get(self, key: str, byte_range: str | None = None) -> Any:
        _check_key(key)
        self.requests += 1
        try:
            if byte_range:
                return self._client.get_object(
                    self._ns, self._bucket, PREFIX + key, range=byte_range
                )
            return self._client.get_object(self._ns, self._bucket, PREFIX + key)
        except Exception as e:
            raise self._error(e) from e

    def get(self, key: str) -> bytes:
        """파일 전체(Objects.get)."""
        data = self._get(key).data.content
        if hashlib.sha256(data).hexdigest() != key:
            raise ObjectProblem("받은 파일이 올린 파일과 달라요")
        return data

    def download(self, key: str, target: Path) -> int:
        """파일을 받는다(Objects.download)."""
        response = self._get(key)
        digest = hashlib.sha256()
        size = 0
        with target.open("wb") as f:
            for block in response.data.raw.stream(_CHUNK, decode_content=False):
                digest.update(block)
                f.write(block)
                size += len(block)
        if digest.hexdigest() != key:
            target.unlink(missing_ok=True)
            raise ObjectProblem("받은 파일이 올린 파일과 달라요")
        return size

    def ranged(self, key: str, start: int | None, end: int | None) -> Ranged:
        """파일의 일부(Objects.ranged)."""
        if start is None:
            response = self._get(key)
            size = int(response.headers["content-length"])
            return Ranged(200, size, 0, size - 1, _stream(response))
        wanted = f"bytes={start}-" + ("" if end is None else str(end))
        response = self._get(key, wanted)
        # Content-Range: bytes 0-1023/4096
        spec = response.headers.get("content-range", "")
        span, _, total = spec.removeprefix("bytes ").partition("/")
        first, _, last = span.partition("-")
        return Ranged(206, int(total), int(first), int(last), _stream(response))

    def delete(self, keys: list[str]) -> None:
        """파일을 지운다(Objects.delete)."""
        import oci

        for key in keys:
            _check_key(key)
            self.requests += 1
            try:
                self._client.delete_object(self._ns, self._bucket, PREFIX + key)
            except oci.exceptions.ServiceError as e:
                if e.status != 404:
                    raise self._error(e) from e
            except Exception as e:
                raise self._error(e) from e

    def list(self) -> dict[str, int]:
        """있는 파일과 크기(Objects.list)."""
        return {k: size for k, (size, _) in self.list_times().items()}

    def list_times(self) -> dict[str, tuple[int, float]]:
        """있는 파일과 크기, 만든 때(Objects.list_times). 1,000개에 요청 하나."""
        found: dict[str, tuple[int, float]] = {}
        start = None
        while True:
            self.requests += 1
            self.list_requests += 1
            try:
                page: Any = self._client.list_objects(
                    self._ns,
                    self._bucket,
                    prefix=PREFIX,
                    start=start,
                    fields="size,timeCreated",
                    limit=1000,
                )
                page: Any = page.data
            except Exception as e:
                raise self._error(e) from e
            for o in page.objects:
                made = o.time_created.timestamp() if o.time_created else 0.0
                found[o.name.removeprefix(PREFIX)] = (int(o.size), made)
            start = page.next_start_with
            if not start:
                return found

    def abort_uploads(self, older_than: float) -> int:
        """덜 끝난 나눠 올리기를 치운다(Objects.abort_uploads)."""
        now, n, page = time.time(), 0, None
        while True:
            self.requests += 1
            self.list_requests += 1
            try:
                got: Any = self._client.list_multipart_uploads(
                    self._ns, self._bucket, limit=1000, page=page
                )
            except Exception as e:
                raise self._error(e) from e
            for u in got.data:
                if now - u.time_created.timestamp() > older_than:
                    self.requests += 1
                    try:
                        self._client.abort_multipart_upload(
                            self._ns, self._bucket, u.object, u.upload_id
                        )
                    except Exception as e:
                        raise self._error(e) from e
                    n += 1
            page = got.headers.get("opc-next-page")
            if not page:
                return n


def _stream(response: Any) -> Iterator[bytes]:
    try:
        yield from response.data.raw.stream(_CHUNK, decode_content=False)
    finally:
        response.data.close()
