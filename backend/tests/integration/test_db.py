"""백업, 되살리기, 표 갱신, 차례 시험. 맥을 포맷한 상황을 흉내 낸다."""

import os
import shutil
import sqlite3
import subprocess
import sys

import pytest
from fakes import JPEG

from ptah import cli, db, register
from ptah.inbox import read_inbox

pytestmark = pytest.mark.usefixtures("stamped")


def wipe():
    """새 맥: DB 파일이 없다."""
    for tail in ("", "-wal", "-shm"):
        db.path().with_name(db.path().name + tail).unlink(missing_ok=True)


def everything(c):
    return c.execute(
        "SELECT t.artist, t.title, t.lyrics_raw, a.title, a.art, a.art_mime"
        " FROM track t JOIN album a USING (album_id) ORDER BY 1, 2"
    ).fetchall()


def test_format_and_restore(pg, box):
    assert db.prepare(pg).startswith("새로 만듦")
    box()
    root = box("노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2")
    with db.connect() as c:
        for song in read_inbox(root).songs:
            register.save(c, song)
        before = everything(c)
    path = db.backup(pg)
    wipe()
    assert db.prepare(pg) == f"{path.name}에서 되살림"
    with db.connect() as c:
        assert everything(c) == before and len(before) == 2
        # 되살린 DB에 이어서 넣을 수 있다
        more = box("노래3/다//앨범3///3:00", "다-노래3", 180, "노래3", "앨범3")
        assert [register.save(c, s) for s in read_inbox(more).songs] == [
            "그대로",
            "그대로",
            "새로 넣음",
        ]


def test_new_mac_restores_from_the_ssd(pg, conn, box):
    """DB가 없는 새 맥은 SSD의 마지막 백업에서 되살린다(사용자 지시)."""
    register.save(conn, read_inbox(box()).songs[0])
    conn.execute(f"UPDATE track SET verified_at = {db.NOW}")
    db.backup(pg)
    conn.close()
    shutil.rmtree(db.path().parent)  # 맥 안의 Application Support/Ptah가 통째로 없다
    assert "되살림" in db.prepare(pg)
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM track WHERE verified_at IS NOT NULL")
        assert c.execute("SELECT title FROM track").fetchall() == [("가끔",)]


def test_empty_db_without_ssd_stops(pg):
    with pytest.raises(db.DbProblem, match="SSD"):
        db.prepare(None)
    assert not db.path().exists()  # 새로 만들지 않는다


def test_ready_db_does_not_need_ssd(pg):
    db.prepare(pg)
    assert db.prepare(None) == "그대로"


def test_missing_db_is_not_made_by_connecting(pg):
    with pytest.raises(db.DbProblem, match="DB가 없습니다"):
        db.connect()
    assert not db.path().exists()


def test_newest_backup_wins(pg, box, conn):
    db.backup(pg)
    register.save(conn, read_inbox(box()).songs[0])
    db.backup(pg)
    conn.close()
    wipe()
    db.prepare(pg)
    with db.connect() as c:
        assert len(everything(c)) == 1


@pytest.mark.parametrize("cut", [0.5, 0.999])
def test_broken_backup_changes_nothing(pg, box, conn, cut):
    register.save(conn, read_inbox(box(image=JPEG + os.urandom(200_000))).songs[0])
    good = db.backup(pg)
    conn.close()
    broken = good.with_name(good.name.replace("ptah-2", "ptah-9"))
    whole = good.read_bytes()
    broken.write_bytes(whole[: int(len(whole) * cut)])
    wipe()
    with pytest.raises(db.DbProblem, match="깨졌습니다"):
        db.prepare(pg)
    assert not db.path().exists()  # 반쯤 되살린 파일을 남기지 않는다
    broken.unlink()
    assert "되살림" in db.prepare(pg)


def test_backup_with_right_mark_but_bad_pages_is_refused(pg, conn, box):
    """지문까지 다시 맞춘 파일도 열어 검사해서 거부한다."""
    register.save(conn, read_inbox(box(image=JPEG + os.urandom(50_000))).songs[0])
    good = db.backup(pg)
    conn.close()
    data = bytearray(good.read_bytes())
    data[len(data) // 2 : len(data) // 2 + 4096] = os.urandom(4096)
    bad = good.with_name("ptah-99990101-000000-000000.part")
    bad.write_bytes(data)
    named = bad.with_name(f"{bad.stem}-{db._mark(bad)}{db.SUFFIX}")
    bad.rename(named)
    wipe()
    with pytest.raises(db.DbProblem):
        db.prepare(pg)
    assert not db.path().exists()


def test_backup_is_checked_before_it_is_kept(pg, conn, monkeypatch):
    def torn(src, target):
        target.write_bytes(b"SQLite format 3\x00" + b"\x00" * 100)

    monkeypatch.setattr(db, "_copy", torn)
    with pytest.raises(db.DbProblem, match="백업 확인"):
        db.backup(pg)
    assert list((pg / "ptah" / "backup").iterdir()) == []


def test_backup_while_writing_is_whole(pg, conn, box):
    """쓰는 중에 백업해도 온라인 백업이라 반만 담기지 않는다."""
    register.save(conn, read_inbox(box()).songs[0])
    with conn.transaction():
        conn.execute("INSERT INTO lyrics_keep VALUES ('쓰는 중')")
        path = db.backup(pg)  # 다른 연결로 읽는다. 끝나지 않은 쓰기는 담지 않는다
    with db._open(path, read_only=True) as c:
        assert c.execute("SELECT count(*) FROM lyrics_keep").fetchone() == (0,)
        assert c.execute("SELECT count(*) FROM track").fetchone() == (1,)


def test_failed_backup_leaves_no_file(pg):
    with pytest.raises(db.DbProblem):
        db.backup(pg)  # DB가 없다
    assert list((pg / "ptah" / "backup").iterdir()) == []


def test_only_recent_backups_are_kept(pg, conn, monkeypatch):
    monkeypatch.setattr(db, "KEEP", 2)
    old_dump = pg / "ptah" / "backup" / "ptah-20261227-210559-0-abc.dump"
    old_dump.parent.mkdir(parents=True, exist_ok=True)
    old_dump.write_bytes(b"pg")
    names = [db.backup(pg).name for _ in range(4)]
    assert [p.name for p in db.backups(pg)] == names[-2:]
    assert old_dump.exists()  # PostgreSQL 때의 마지막 백업은 지우지 않는다


def test_new_schema_file_applies_after_restore(pg, conn, monkeypatch, tmp_path):
    db.backup(pg)
    conn.close()
    wipe()
    folder = tmp_path / "pkg" / "schema"
    shutil.copytree(db.files("ptah").joinpath("schema"), folder)  # type: ignore[arg-type]
    (folder / "9999_x.sql").write_text("CREATE TABLE later (x INTEGER) STRICT;")
    monkeypatch.setattr(db, "files", lambda _: folder.parent)
    assert db.prepare(pg).endswith("표 적용 9999")
    assert db.prepare(pg) == "그대로"


def later_schema(monkeypatch, tmp_path):
    """새 판이 표 모양을 바꾸는 SQL 하나를 더 가져온 상황."""
    folder = tmp_path / "pkg" / "schema"
    shutil.copytree(db.files("ptah").joinpath("schema"), folder)  # type: ignore[arg-type]
    (folder / "9999_x.sql").write_text("CREATE TABLE later (x INTEGER) STRICT;")
    monkeypatch.setattr(db, "files", lambda _: folder.parent)


def test_shape_change_backs_up_first(pg, conn, box, monkeypatch, tmp_path):
    box("노래/가수//앨범///3:00", "가수-노래", 180, "노래", "앨범")
    conn.close()
    later_schema(monkeypatch, tmp_path)
    assert db.backups(pg) == []
    assert db.prepare(pg).endswith("표 적용 9999")
    (saved,) = db.backups(pg)
    with sqlite3.connect(saved) as old:
        names = {n for (n,) in old.execute("SELECT name FROM sqlite_schema")}
    assert "later" not in names  # 바꾸기 전의 모양 그대로 남았다
    assert db.prepare(pg) == "그대로"
    assert len(db.backups(pg)) == 1  # 바꿀 것이 없으면 뜨지 않는다


def test_shape_change_without_ssd_backs_up_beside_the_db(
    pg, conn, monkeypatch, tmp_path
):
    conn.close()
    later_schema(monkeypatch, tmp_path)
    assert db.prepare(None).endswith("표 적용 9999")
    (saved,) = (db.path().parent / "backup").glob("ptah-*.sqlite3")
    db.check_file(saved)
    assert db.backups(pg) == []


def test_failed_backup_leaves_the_shape_alone(pg, conn, monkeypatch, tmp_path):
    conn.close()
    later_schema(monkeypatch, tmp_path)

    def broken(home, file=None):
        raise db.DbProblem("백업 실패: 디스크가 가득 참")

    monkeypatch.setattr(db, "backup", broken)
    with pytest.raises(db.DbProblem, match="백업 실패"):
        db.prepare(pg)
    with db.connect() as c:
        found = c.execute("SELECT name FROM sqlite_schema WHERE name = 'later'")
        assert found.fetchall() == []


def test_half_applied_schema_is_undone(pg, conn, monkeypatch, tmp_path):
    folder = tmp_path / "pkg" / "schema"
    shutil.copytree(db.files("ptah").joinpath("schema"), folder)  # type: ignore[arg-type]
    (folder / "9999_x.sql").write_text(
        "CREATE TABLE later (x INTEGER) STRICT; INSERT INTO applied VALUES ('0001');"
    )
    monkeypatch.setattr(db, "files", lambda _: folder.parent)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        db.prepare(pg)
    found = conn.execute("SELECT name FROM sqlite_schema WHERE name = 'later'")
    assert found.fetchall() == []
    assert not conn.in_transaction


def test_other_tools_cannot_write_without_the_checks(pg, conn, box):
    """함수를 등록하지 않은 연결(다른 도구)은 이름 칸을 쓰지 못한다."""
    register.save(conn, read_inbox(box()).songs[0])
    with sqlite3.connect(db.path()) as other:
        with pytest.raises(sqlite3.OperationalError, match="unknown function"):
            other.execute("UPDATE track SET title = '다른 곡'")
        assert other.execute("SELECT title FROM track").fetchall() == [("가끔",)]


# ── 차례


def test_turn_is_released_when_the_process_dies(pg, tmp_path):
    """명령줄이 죽으면 차례가 풀린다(사용자 지시)."""
    child = (
        "import os, sys, time\n"
        "from ptah import db\n"
        "db.take_turn('명령줄의 lyrics')\n"
        "print('잡음', flush=True)\n"
        "time.sleep(60)\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", child], stdout=subprocess.PIPE, text=True
    ) as run:
        assert run.stdout is not None
        assert run.stdout.readline() == "잡음\n"
        with pytest.raises(db.Busy, match="명령줄의 lyrics"):
            db.take_turn("화면의 lyrics")
        run.kill()
        run.wait()
    db.take_turn("화면의 lyrics").close()


# ── 명령줄


@pytest.fixture
def ssd(pg, monkeypatch):
    """명령줄이 시험 DB와 임시 SSD를 쓰게 한다."""
    monkeypatch.setenv("PTAH_HOME", str(pg))
    return pg


def test_commands_from_empty_to_restored(ssd, box, capsys):
    root = box()
    assert cli.main(["up"]) == 0
    assert "백업이 없습니다" in capsys.readouterr().out
    assert cli.main(["add", str(root)]) == 0
    assert not (ssd / "ptah" / "backup").exists()
    assert cli.main(["add", str(root), "--write"]) == 0
    assert "새로 넣음 1" in capsys.readouterr().out
    assert len(db.backups(ssd)) == 1
    cli.main(["add", str(root), "--write"])
    assert len(db.backups(ssd)) == 1  # 바뀐 것이 없으면 백업도 없다
    wipe()
    assert cli.main(["up"]) == 0
    out = capsys.readouterr().out
    assert "되살림" in out and "곡 1, 확인할 곡 0, 다듬을 가사 1" in out


def test_inbox_on_ssd_is_the_default(ssd, box, capsys):
    cli.main(["up"])
    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])
    assert cli.main(["add", "--write"]) == 0
    assert "새로 넣음 1" in capsys.readouterr().out


def test_lyrics_saves_what_was_done_before_the_model_died(
    ssd, box, capsys, monkeypatch
):
    from contextlib import nullcontext

    from ptah.gemma import ModelOff

    box(words="첫 줄이야 정말")
    root = box(
        "노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2", words="둘째야 정말"
    )
    cli.main(["up"])
    cli.main(["add", str(root), "--write"])

    def dies(prompt, text):
        if "둘째" in text:
            raise ModelOff("꺼짐")
        return text

    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", lambda: dies)
    assert cli.main(["lyrics"]) == 1
    assert len(db.backups(ssd)) == 2 and "이어서" in capsys.readouterr().out
    monkeypatch.setattr(cli, "ask_gemma", lambda: lambda p, t: t)
    assert cli.main(["lyrics"]) == 0
    with db.connect() as c:
        row = c.execute("SELECT count(*) FROM track WHERE lyrics_made IS NULL")
        assert row.fetchone() == (0,)


def test_run_waits_for_the_stamp(ssd, box, capsys, monkeypatch):
    from contextlib import nullcontext

    from fakes import spelling

    from ptah import register

    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", spelling)
    cli.main(["up"])
    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])
    cli.main(["add", "--write"])
    with db.connect() as conn:
        conn.execute("UPDATE track SET verified_at = NULL")
        track_id = register.unverified(conn)[0][0]
    monkeypatch.setattr(cli, "save", lambda *_: "그대로")
    assert cli.main(["run"]) == 1
    out = capsys.readouterr().out
    assert "기다리는 곡 1" in out and "만듦 0" in out
    assert cli.main(["unverified"]) == 0
    assert f"{track_id}	가끔/Crush//" in capsys.readouterr().out
    assert cli.main(["verify", str(track_id), "999"]) == 1
    assert cli.main(["verify", str(track_id)]) == 0
    assert cli.main(["run"]) == 0
    assert "만듦 1" in capsys.readouterr().out


def test_run_goes_from_raw_to_finished_mp3(ssd, box, capsys, monkeypatch):
    from contextlib import nullcontext

    from fakes import spelling

    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", spelling)
    cli.main(["up"])
    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])
    assert cli.main(["run"]) == 0
    assert "만듦 1" in capsys.readouterr().out
    assert (ssd / "노래" / "Crush-가끔.mp3").is_file()
    with (ssd / "노래raw" / "노래.txt").open("a", encoding="utf-8") as f:
        f.write("없는 곡/가수//앨범///3:00\n")
    assert cli.main(["run"]) == 1  # 나머지는 끝까지 가되 못 넣은 곡을 알린다
    assert "그대로 1, 실패 0" in capsys.readouterr().out
    (ssd / "딴 곳").mkdir()
    assert cli.main(["folders", str(ssd / "노래raw"), str(ssd / "딴 곳")]) == 0
    assert cli.main(["mp3"]) == 0
    assert (ssd / "딴 곳" / "Crush-가끔.mp3").is_file()


def test_limit_makes_only_a_few_songs(ssd, box, capsys, monkeypatch):
    from contextlib import nullcontext

    from fakes import spelling

    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", spelling)
    cli.main(["up"])
    root = ssd
    for n in "가나다":
        root = box(f"노래/{n}//앨범///3:00", f"{n}-노래", 180, f"노래({n})", "앨범")
    shutil.copytree(root, ssd / "노래raw", ignore=lambda *_: ["SSD"])
    cli.main(["add", "--write"])
    cli.main(["lyrics", "--limit", "2"])
    cli.main(["mp3"])
    assert "만듦 2" in capsys.readouterr().out
    cli.main(["lyrics"])
    cli.main(["mp3"])
    assert "만듦 1, 고침 0, 그대로 2" in capsys.readouterr().out
