"""백업, 되살리기, 표 갱신 시험. 맥을 포맷한 상황을 흉내 낸다."""

import os
import shutil

import pytest
from fakes import JPEG

from ptah import cli, db, register
from ptah.inbox import read_inbox

T = "ptah_test"


pytestmark = pytest.mark.usefixtures("stamped")


def wipe():
    with db.connect(T) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("CREATE SCHEMA public")


def everything(c):
    return c.execute(
        "SELECT t.artist, t.title, t.lyrics_raw, a.title, a.art, a.art_mime"
        " FROM track t JOIN album a USING (album_id) ORDER BY 1, 2"
    ).fetchall()


def test_format_and_restore(pg, box):
    assert db.prepare(pg, T).startswith("새로 만듦")
    box()
    root = box("노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2")
    with db.connect(T) as c:
        for song in read_inbox(root).songs:
            register.save(c, song)
        before = everything(c)
    path = db.backup(pg, T)
    wipe()
    assert db.prepare(pg, T) == f"{path.name}에서 되살림"
    with db.connect(T) as c:
        assert everything(c) == before and len(before) == 2
        # 되살린 DB에 이어서 넣을 수 있다
        more = box("노래3/다//앨범3///3:00", "다-노래3", 180, "노래3", "앨범3")
        assert [register.save(c, s) for s in read_inbox(more).songs] == [
            "그대로",
            "그대로",
            "새로 넣음",
        ]


def test_empty_db_without_ssd_stops(pg):
    with pytest.raises(db.DbProblem, match="SSD"):
        db.prepare(None, T)


def test_ready_db_does_not_need_ssd(pg):
    db.prepare(pg, T)
    assert db.prepare(None, T) == "그대로"


def test_newest_backup_wins(pg, box, conn):
    db.backup(pg, T)
    register.save(conn, read_inbox(box()).songs[0])
    db.backup(pg, T)
    conn.close()
    wipe()
    db.prepare(pg, T)
    with db.connect(T) as c:
        assert len(everything(c)) == 1


@pytest.mark.parametrize("cut", [0.5, 0.999])
def test_broken_backup_changes_nothing(pg, box, conn, cut):
    register.save(conn, read_inbox(box(image=JPEG + os.urandom(200_000))).songs[0])
    good = db.backup(pg, T)
    conn.close()
    broken = good.with_name(good.name.replace("ptah-2", "ptah-9"))
    whole = good.read_bytes()
    broken.write_bytes(whole[: int(len(whole) * cut)])
    wipe()
    with pytest.raises(db.DbProblem, match="깨졌습니다"):
        db.prepare(pg, T)
    broken.unlink()
    assert "되살림" in db.prepare(pg, T)


def test_unreadable_backup_is_not_kept(pg, conn, monkeypatch):
    real = db._run

    def torn(args, what, **files):
        done = real(args, what, **files)
        if args[0] == "pg_dump":
            files["stdout"].truncate(files["stdout"].tell() // 2)
        return done

    monkeypatch.setattr(db, "_run", torn)
    with pytest.raises(db.DbProblem, match="백업 확인"):
        db.backup(pg, T)
    assert list((pg / "ptah" / "backup").iterdir()) == []


def test_failed_backup_leaves_no_file(pg):
    with pytest.raises(db.DbProblem, match="백업"):
        db.backup(pg, "없는_db")
    assert list((pg / "ptah" / "backup").iterdir()) == []


def test_only_recent_backups_are_kept(pg, conn, monkeypatch):
    monkeypatch.setattr(db, "KEEP", 2)
    names = [db.backup(pg, T).name for _ in range(4)]
    assert [p.name for p in db.backups(pg)] == names[-2:]


def test_new_schema_file_applies_after_restore(pg, conn, monkeypatch, tmp_path):
    db.backup(pg, T)
    conn.close()
    wipe()
    folder = tmp_path / "pkg" / "schema"
    folder.mkdir(parents=True)
    (folder / "0002_x.sql").write_text("CREATE TABLE later (x int)")
    monkeypatch.setattr(db, "files", lambda _: folder.parent)
    assert db.prepare(pg, T).endswith("표 적용 0002")
    assert db.prepare(pg, T) == "그대로"


def test_half_applied_schema_is_undone(pg, conn, monkeypatch, tmp_path):
    folder = tmp_path / "pkg" / "schema"
    folder.mkdir(parents=True)
    (folder / "0002_x.sql").write_text(
        "CREATE TABLE later (x int); INSERT INTO applied VALUES ('0002')"
    )
    monkeypatch.setattr(db, "files", lambda _: folder.parent)
    with pytest.raises(Exception, match="duplicate"):
        db.prepare(pg, T)
    assert conn.execute("SELECT to_regclass('later')").fetchone() == (None,)


@pytest.fixture
def ssd(pg, monkeypatch):
    """명령줄이 시험 DB와 임시 SSD를 쓰게 한다."""
    real = db.connect
    monkeypatch.setattr(db, "connect", lambda dbname=T: real(T))
    monkeypatch.setattr(db.backup, "__defaults__", (T,))
    monkeypatch.setattr(db.prepare, "__defaults__", (T,))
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
