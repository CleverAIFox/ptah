"""백업과 복원: 백업만으로 빈 DB에 되살려 모든 줄, 칸, 파일이 같은지 본다."""

from __future__ import annotations

import hashlib
from pathlib import Path

import oracledb
import pytest

from ptah import archive, backup
from ptah.library import Alias, Change, EditRow, Library, Mp3
from ptah.objects import DirObjects

from .conftest import OWNER
from .test_library import JPEG, PNG, add, lib, song  # noqa: F401 - 픽스처

__all__ = ["lib"]


def stored(objects: DirObjects, tmp_path: Path, name: str) -> Mp3:
    data = f"지어낸 mp3 {name}".encode() * 50
    key = hashlib.sha256(data).hexdigest()
    src = tmp_path / key
    src.write_bytes(data)
    size = objects.put(key, src)
    return Mp3(key, size, 180000, hashlib.sha256(b"t" + data).hexdigest(), key)


def fill(lib: Library, objects: DirObjects, tmp_path: Path) -> None:
    a, b, c = add(
        lib,
        song("가", mp3=stored(objects, tmp_path, "가")),
        song(
            "나",
            album="둘",
            art=PNG,
            art_mime="image/png",
            mp3=stored(objects, tmp_path, "나"),
            edits=[EditRow(1, "웬지", "왠지", True, "맞음")],
        ),
        song("다", lyrics_raw=None, lyrics=None, mp3=stored(objects, tmp_path, "다")),
    )
    lib.verify([a])
    lib.edit([b], Change(artist="새 가수"), {b: stored(objects, tmp_path, "나2")})
    lib.delete([c])
    p = lib.new_playlist("밤")
    lib.set_playlist(p, [b, a, c])
    lib.keep("사랑해")
    lib.add(  # 별칭과 그 수정 기록도 백업에서 되살아난다
        [song("라", "새 가수", mp3=stored(objects, tmp_path, "라"))],
        [Alias("newsinger", "New Singer", "새 가수")],
    )


def test_backup_then_restore_into_empty_db(
    lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    objects = DirObjects(tmp_path / "objects")
    fill(lib, objects, tmp_path)
    bucket = backup.DirBucket(tmp_path / "hf")
    archive.take(lib, objects, bucket)
    before = lib.dump()
    keys = archive.file_keys(before)
    assert len(keys) == 7  # 앨범아트 둘, mp3 다섯(되돌리기용 옛 mp3 포함)

    with pytest.raises(archive.RestoreProblem, match="빈 DB"):
        archive.restore(oracle_owner, DirObjects(tmp_path / "x"), bucket)

    cur = oracle_owner.cursor()
    for table in reversed(archive.ORDER):
        cur.execute(f"DELETE FROM {OWNER}.{table}")
    oracle_owner.commit()
    oracle_owner.cursor().execute(f"ALTER SESSION SET CURRENT_SCHEMA = {OWNER}")
    fresh = DirObjects(tmp_path / "fresh")
    counts = archive.restore(oracle_owner, fresh, bucket)
    assert counts["track"] == 4 and counts["track_change"] == 2
    assert counts["artist_alias"] == 1

    after = lib.dump()
    result = archive.compare(before, after)
    assert result.same, result.different
    assert result.tables["track"] == 4
    assert lib.aliases()["newsinger"].artist == "새 가수"
    files = archive.compare_files(keys, fresh, bucket, lib)
    assert files.same and files.files == 7
    assert set(fresh.list()) == {k for k in keys if k in objects.list()}

    # 되살린 뒤에도 번호와 되돌리기가 이어진다
    assert lib.undo(lib.last_change()["change_set_id"]).kind == "삭제"  # type: ignore[index]
    new = lib.new_playlist("새벽")
    assert new > max(r["playlist_id"] for r in before["playlist"])


def test_compare_finds_a_changed_cell() -> None:
    a = {"track": [{"track_id": 1, "title": "가"}]}
    b = {"track": [{"track_id": 1, "title": "나"}]}
    assert archive.compare(a, b).different == ["track: 1줄이 다름"]


def _old_backup(bucket: backup.DirBucket, drop: tuple[str, ...]) -> None:
    """가장 새 manifest에서 표를 뺀다(그 표가 없던 때의 백업)."""
    import json

    (path,) = sorted((bucket.root / "manifests").glob("*.json"))[-1:]
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for table in drop:
        del manifest["tables"][table]
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def _empty(oracle_owner: oracledb.Connection) -> None:
    cur = oracle_owner.cursor()
    for table in reversed(archive.ORDER):
        cur.execute(f"DELETE FROM {OWNER}.{table}")
    oracle_owner.commit()
    oracle_owner.cursor().execute(f"ALTER SESSION SET CURRENT_SCHEMA = {OWNER}")


def test_backup_without_alias_tables_restores_them_empty(
    lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    objects = DirObjects(tmp_path / "objects")
    add(lib, song("가", mp3=stored(objects, tmp_path, "가")))
    bucket = backup.DirBucket(tmp_path / "hf")
    archive.take(lib, objects, bucket)
    _old_backup(bucket, archive.LATER)
    _empty(oracle_owner)
    counts = archive.restore(oracle_owner, DirObjects(tmp_path / "fresh"), bucket)
    assert counts["track"] == 1 and counts["artist_alias"] == 0
    assert counts["artist_alias_change"] == 0 and lib.aliases() == {}


def test_backup_missing_an_original_table_still_fails(
    lib: Library, oracle_owner: oracledb.Connection, tmp_path: Path
) -> None:
    objects = DirObjects(tmp_path / "objects")
    add(lib, song("가", mp3=stored(objects, tmp_path, "가")))
    bucket = backup.DirBucket(tmp_path / "hf")
    archive.take(lib, objects, bucket)
    _old_backup(bucket, ("lyrics_keep",))
    _empty(oracle_owner)
    with pytest.raises(backup.BackupError, match="lyrics_keep"):
        archive.restore(oracle_owner, DirObjects(tmp_path / "fresh"), bucket)
    assert lib.songs() == []  # 아무것도 넣지 않았다
