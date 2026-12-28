"""mp3를 두는 곳의 약속(폴더판). 오라클 Object Storage판은 실제 확인(§8)에서 본다."""

import hashlib
from pathlib import Path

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
