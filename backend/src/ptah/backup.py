"""허깅페이스 비공개 버킷의 복원용 사본(ADR-0013, docs/db/model.md 「백업의 모양」).

DB 제품과 상관없는 모양이다.

- ``files/<sha256>``: 앨범아트와 완성 mp3. 이름은 내용의 sha256. 같으면 한 번만 올린다.
- ``tables/<때>/<표>.jsonl``: 표마다 한 줄에 한 행. 때는 ISO 8601(UTC).
- ``manifests/<때>.json``: 그때의 표 파일과 지문, 가리키는 파일과 크기.
  맨 마지막에 올린다.

최근 30개 manifest를 남기고, 어느 manifest도 가리키지 않는 파일만 지운다.
평소에는 읽지 않는다. 되살릴 때와 하루 한 번 온전한지 볼 때만 읽는다.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
import weakref
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol

FORMAT = 1
KEEP = 30
# 한 앱 안에서 백업은 한 번에 하나만 쓴다. 정리가 다른 백업이 막 올린 것을 지우지 않게
_WRITING = threading.Lock()
# 이 앱이 최근에 쓴 manifest. 허깅페이스 목록은 늦게 보일 수 있어 정리할 때 이것도 센다
RECENT_SEC = 3600
_recent: weakref.WeakKeyDictionary[Any, dict[str, tuple[float, dict[str, Any]]]] = (
    weakref.WeakKeyDictionary()
)
BUCKET = "ptah-backup"
TOKEN_NAME = "ptah-hf-token"


class BackupError(Exception):
    """백업을 만들거나 읽지 못했다. 화면에 보일 까닭을 담는다."""


class Bucket(Protocol):
    """백업을 두는 곳. 경로는 버킷 안의 상대 경로다."""

    def list(self, prefix: str) -> dict[str, int]:
        """경로가 prefix로 시작하는 파일과 크기."""
        ...

    def put(self, items: list[tuple[bytes, str]]) -> None:
        """여러 파일을 올린다."""
        ...

    def get(self, path: str) -> bytes:
        """파일 하나를 받는다. 없으면 FileNotFoundError."""
        ...

    def delete(self, paths: list[str]) -> None:
        """여러 파일을 지운다."""
        ...


class DirBucket:
    """폴더 하나를 버킷처럼 쓴다. 시험과 되살리기 시험(.tmp)에 쓴다."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def list(self, prefix: str) -> dict[str, int]:
        """Bucket과 같다."""
        base = self.root / prefix
        if not base.exists():
            return {}
        return {
            p.relative_to(self.root).as_posix(): p.stat().st_size
            for p in base.rglob("*")
            if p.is_file()
        }

    def put(self, items: list[tuple[bytes, str]]) -> None:
        """Bucket과 같다."""
        for data, path in items:
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

    def get(self, path: str) -> bytes:
        """Bucket과 같다."""
        return (self.root / path).read_bytes()

    def delete(self, paths: list[str]) -> None:
        """Bucket과 같다."""
        for path in paths:
            (self.root / path).unlink(missing_ok=True)


class HfBucket:
    """허깅페이스 Storage Bucket.

    토큰은 키체인 ``ptah-hf-token``이며 그 버킷만 읽고 쓴다.
    """

    def __init__(self, token: str | None = None, bucket: str = BUCKET) -> None:
        from huggingface_hub import HfApi  # 앱을 켤 때 늦추지 않게 쓸 때 부른다

        token = token or os.environ.get("PTAH_HF_TOKEN") or _keychain(TOKEN_NAME)
        if not token:
            raise BackupError("허깅페이스 열쇠가 키체인에 없어요(ptah-hf-token)")
        self.api = HfApi(token=token)
        namespace = self.api.whoami()["name"]
        self.id = f"{namespace}/{bucket}"

    def list(self, prefix: str) -> dict[str, int]:
        """Bucket과 같다."""
        from huggingface_hub import BucketFile
        from huggingface_hub.errors import EntryNotFoundError

        try:
            tree = self.api.list_bucket_tree(self.id, prefix=prefix, recursive=True)
            return {
                f.path: f.size
                for f in tree
                if isinstance(f, BucketFile) and f.path.startswith(prefix)
            }
        except EntryNotFoundError:
            return {}

    def put(self, items: list[tuple[bytes, str]]) -> None:
        """Bucket과 같다."""
        for start in range(0, len(items), 50):  # 한 번에 너무 많이 보내지 않는다
            self.api.batch_bucket_files(self.id, add=list(items[start : start + 50]))

    def get(self, path: str) -> bytes:
        """Bucket과 같다."""
        from . import jobs

        with jobs.scratch("백업받기") as tmp:
            target = tmp / "f"
            self.api.download_bucket_files(
                self.id, [(path, target)], raise_on_missing_files=True
            )
            return target.read_bytes()

    def delete(self, paths: list[str]) -> None:
        """Bucket과 같다."""
        for start in range(0, len(paths), 100):
            self.api.batch_bucket_files(self.id, delete=paths[start : start + 100])


def _keychain(name: str) -> str | None:
    found = subprocess.run(
        ["security", "find-generic-password", "-s", name, "-w"],
        capture_output=True,
        text=True,
    )
    return found.stdout.strip() or None if found.returncode == 0 else None


def sha256(data: bytes) -> str:
    """내용의 지문(SHA-256, 소문자 16진수)."""
    return hashlib.sha256(data).hexdigest()


def _value(v: object) -> object:
    if isinstance(v, datetime):
        utc = v.astimezone(UTC) if v.tzinfo else v.replace(tzinfo=UTC)
        return utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, bytes | bytearray | memoryview):
        raise BackupError("표에 파일 내용이 있어요. 파일은 files/로 따로 올린다")
    return v


def jsonl(rows: Iterable[Mapping[str, object]]) -> bytes:
    """행들을 JSON Lines로 만든다. 키는 정렬하고 글자는 그대로 둔다."""
    lines = [
        json.dumps(
            {k: _value(v) for k, v in row.items()}, ensure_ascii=False, sort_keys=True
        )
        for row in rows
    ]
    return ("\n".join(lines) + "\n" if lines else "").encode()


def stamp_now() -> str:
    """백업 이름에 쓰는 때(UTC, 마이크로초까지)."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def write(
    bucket: Bucket,
    tables: Mapping[str, Iterable[Mapping[str, object]]],
    file_keys: set[str],
    fetch: Callable[[str], bytes],
    *,
    stamp: str | None = None,
    keep: int = KEEP,
) -> str:
    """새 백업을 남기고 manifest 경로를 돌려준다.

    파일 → 표 → manifest 순서로 올린다. 받은 파일의 지문이 이름과 다르면 멈추고
    manifest를 남기지 않는다.

    Raises:
        BackupError: 받은 파일의 지문이 다르다.
    """
    with _WRITING:
        return _write(bucket, tables, file_keys, fetch, stamp=stamp, keep=keep)


def _write(
    bucket: Bucket,
    tables: Mapping[str, Iterable[Mapping[str, object]]],
    file_keys: set[str],
    fetch: Callable[[str], bytes],
    *,
    stamp: str | None,
    keep: int,
) -> str:
    stamp = stamp or stamp_now()
    have = bucket.list("files/")
    sizes: dict[str, int] = {}
    pending: list[tuple[bytes, str]] = []
    for key in sorted(file_keys):
        path = f"files/{key}"
        if path in have:
            sizes[key] = have[path]
            continue
        data = fetch(key)
        if sha256(data) != key:
            raise BackupError(f"받은 파일의 지문이 이름과 달라요({key[:12]})")
        sizes[key] = len(data)
        pending.append((data, path))
        if sum(len(d) for d, _ in pending) > 200_000_000:  # 메모리에 너무 쌓지 않는다
            bucket.put(pending)
            pending = []
    if pending:
        bucket.put(pending)
    manifest: dict[str, Any] = {
        "format": FORMAT,
        "made_at": stamp,
        "tables": {},
        "files": sizes,
    }
    table_files: list[tuple[bytes, str]] = []
    for name, rows in tables.items():
        materialized = list(rows)
        data = jsonl(materialized)
        path = f"tables/{stamp}/{name}.jsonl"
        table_files.append((data, path))
        manifest["tables"][name] = {
            "path": path,
            "sha256": sha256(data),
            "rows": len(materialized),
        }
    bucket.put(table_files)
    name = f"manifests/{stamp}.json"
    body = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=1).encode()
    bucket.put([(body, name)])
    # 목록은 늦게 보일 수 있다(허깅페이스). 최근에 쓴 manifest는 목록과 상관없이 지킨다
    now = time.monotonic()
    mine = _recent.setdefault(bucket, {})
    mine[name] = (now, manifest)
    for n in [n for n, (at, _) in mine.items() if now - at > RECENT_SEC]:
        del mine[n]
    prune(bucket, keep, fresh={n: m for n, (_, m) in mine.items()})
    return name


def _manifests(bucket: Bucket) -> list[str]:
    return sorted(p for p in bucket.list("manifests/") if p.endswith(".json"))


def prune(
    bucket: Bucket, keep: int = KEEP, fresh: Mapping[str, dict[str, Any]] | None = None
) -> list[str]:
    """최근 keep개만 남기고, 남은 manifest가 가리키지 않는 표와 파일을 지운다.

    `fresh`는 이 앱이 최근에 올린 manifest(경로와 내용)다. 버킷의 목록에 아직
    보이지 않아도 있는 것으로 센다. 다른 백업이 한창 올리는 중인 것은 `write`의
    잠금이 막는다(한 앱 안에서 백업은 한 번에 하나).
    """
    fresh = dict(fresh or {})
    names = sorted(set(_manifests(bucket)) | set(fresh))
    gone = names[:-keep] if len(names) > keep else []
    if gone:
        bucket.delete(gone)
        for n in gone:
            fresh.pop(n, None)
    kept = [
        fresh[n] if n in fresh else json.loads(bucket.get(n)) for n in names[-keep:]
    ]
    used_files = {f"files/{k}" for m in kept for k in m["files"]}
    used_tables = {t["path"] for m in kept for t in m["tables"].values()}
    extra = [p for p in bucket.list("files/") if p not in used_files]
    extra += [p for p in bucket.list("tables/") if p not in used_tables]
    if extra:
        bucket.delete(extra)
    return gone + extra


@dataclass
class Restored:
    """백업 하나에서 되살린 것. 파일은 쓸 때 받는다."""

    manifest: dict[str, Any]
    tables: dict[str, list[dict[str, Any]]]
    file: Callable[[str], bytes]


def read(bucket: Bucket, name: str | None = None) -> Restored:
    """가장 새 백업(또는 name)을 읽는다. 표의 지문을 견준다.

    Raises:
        BackupError: 백업이 없거나 표의 지문이 다르다.
    """
    names = _manifests(bucket)
    if not names:
        raise BackupError("백업이 없어요")
    name = name or names[-1]
    manifest = json.loads(bucket.get(name))
    tables: dict[str, list[dict[str, Any]]] = {}
    for table, info in manifest["tables"].items():
        data = bucket.get(info["path"])
        if sha256(data) != info["sha256"]:
            raise BackupError(f"백업의 {table} 표 지문이 달라요")
        tables[table] = [
            json.loads(line) for line in data.decode().splitlines() if line
        ]
        if len(tables[table]) != info["rows"]:
            raise BackupError(f"백업의 {table} 표 줄 수가 달라요")

    def file(key: str) -> bytes:
        data = bucket.get(f"files/{key}")
        if sha256(data) != key:
            raise BackupError(f"백업 파일의 지문이 달라요({key[:12]})")
        return data

    return Restored(manifest, tables, file)


def check(bucket: Bucket) -> list[str]:
    """가장 새 manifest가 온전하고 가리키는 파일이 다 있는지. 비면 괜찮다.

    파일은 받지 않고 목록의 크기만 견준다(하루 한 번 앱을 열 때).
    """
    try:
        restored = read(bucket)
    except (BackupError, FileNotFoundError, json.JSONDecodeError) as e:
        return [str(e)]
    have = bucket.list("files/")
    problems = []
    for key, size in restored.manifest["files"].items():
        path = f"files/{key}"
        if path not in have:
            problems.append(f"백업 파일이 없음: {key[:12]}")
        elif have[path] != size:
            problems.append(f"백업 파일 크기가 다름: {key[:12]}")
    return problems
