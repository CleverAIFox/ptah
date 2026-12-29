"""mp3를 두는 곳의 약속(폴더판). 오라클 Object Storage판은 실제 확인(§8)에서 본다."""

import hashlib
from pathlib import Path
from typing import Any

import pytest

from ptah.objects import DirObjects, ObjectProblem


def put(o: DirObjects, tmp_path: Path, data: bytes) -> str:
    key = hashlib.sha256(data).hexdigest()
    src = tmp_path / "src"
    src.write_bytes(data)
    assert o.put(key, src) == len(data)
    return key


def test_put_get_and_wrong_name(tmp_path: Path) -> None:
    o = DirObjects(tmp_path / "b")
    key = put(o, tmp_path, b"abc" * 100)
    assert o.get(key) == b"abc" * 100
    assert o.list() == {key: 300}
    src = tmp_path / "other"
    src.write_bytes(b"x")
    with pytest.raises(ObjectProblem, match="지문"):
        o.put(key, src)
    with pytest.raises(ObjectProblem, match="sha256"):
        o.get("../etc")


def test_ranges(tmp_path: Path) -> None:
    o = DirObjects(tmp_path / "b")
    data = bytes(range(256)) * 10
    key = put(o, tmp_path, data)
    whole = o.ranged(key, None, None)
    assert (whole.status, whole.size, b"".join(whole.body)) == (200, 2560, data)
    part = o.ranged(key, 100, 199)
    assert (part.status, part.start, part.end, part.length) == (206, 100, 199, 100)
    assert b"".join(part.body) == data[100:200]
    tail = o.ranged(key, 2500, None)
    assert b"".join(tail.body) == data[2500:]
    over = o.ranged(key, 2500, 99999)
    assert over.end == 2559
    with pytest.raises(ObjectProblem, match="범위"):
        o.ranged(key, 2560, None)


def test_delete_and_requests(tmp_path: Path) -> None:
    o = DirObjects(tmp_path / "b")
    key = put(o, tmp_path, b"a")
    o.delete([key, "0" * 64])
    assert o.list() == {}
    assert o.requests == 4  # put, delete 둘, list


def _oci_with(client: object) -> object:
    """진짜 오라클에 붙지 않는 OciObjects(가짜 클라이언트)."""
    from ptah.objects import OciObjects

    o = OciObjects.__new__(OciObjects)
    o._client = client  # type: ignore[attr-defined]
    o._ns, o._bucket = "ns", "b"  # type: ignore[attr-defined]
    o.requests = o.list_requests = 0
    return o


def test_oci_listing_pages_and_times() -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace as NS

    from ptah.objects import PREFIX

    when = datetime(2026, 12, 1, tzinfo=UTC)
    pages = {
        None: NS(
            objects=[NS(name=PREFIX + "a" * 64, size=5, time_created=when)],
            next_start_with="x",
        ),
        "x": NS(
            objects=[NS(name=PREFIX + "b" * 64, size=7, time_created=when)],
            next_start_with=None,
        ),
    }
    seen: list[str] = []

    class Client:
        def list_objects(self, ns, bucket, prefix, start, fields, limit):  # noqa: ANN001, ANN202, PLR0913
            seen.append(fields)
            return NS(data=pages[start])

    o: Any = _oci_with(Client())
    got = o.list_times()
    assert got == {"a" * 64: (5, when.timestamp()), "b" * 64: (7, when.timestamp())}
    assert o.list() == {"a" * 64: 5, "b" * 64: 7}
    assert o.list_requests == 4 and seen[0] == "size,timeCreated"  # 1,000개에 하나


def test_oci_aborts_only_old_multipart_uploads() -> None:
    import time
    from datetime import UTC, datetime
    from types import SimpleNamespace as NS

    now = time.time()
    old = NS(
        object="o1",
        upload_id="u1",
        time_created=datetime.fromtimestamp(now - 2 * 86400, UTC),
    )
    new = NS(
        object="o2", upload_id="u2", time_created=datetime.fromtimestamp(now - 60, UTC)
    )
    aborted: list[str] = []

    class Client:
        def list_multipart_uploads(self, ns, bucket, limit, page):  # noqa: ANN001, ANN202
            return NS(data=[old, new], headers={})

        def abort_multipart_upload(self, ns, bucket, name, upload_id):  # noqa: ANN001, ANN202
            aborted.append(upload_id)

    o: Any = _oci_with(Client())
    assert o.abort_uploads(86400) == 1 and aborted == ["u1"]
