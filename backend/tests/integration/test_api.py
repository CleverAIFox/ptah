"""화면 서버 시험. 같은 맥 안의 요청만 받고, 명령줄과 같은 함수로 같은 결과를 낸다."""

import base64
import shutil
import threading
import time
from contextlib import nullcontext

import pytest
from fakes import JPEG, mp3, spelling
from fastapi.testclient import TestClient

from ptah import api, cli, db

BASE = "http://127.0.0.1:8433"


@pytest.fixture
def ssd(pg, monkeypatch):
    """서버가 시험 DB(conftest의 PTAH_DB)와 임시 SSD를 쓰게 한다."""
    monkeypatch.setenv("PTAH_HOME", str(pg))
    db.prepare(pg)
    return pg


@pytest.fixture
def client():
    return TestClient(api.create_app(8433), base_url=BASE)


def everything():
    with db.connect() as c:
        return c.execute(
            "SELECT t.track_id, t.artist, t.title, t.duration_ms, t.source,"
            " t.lyrics_raw, t.lyrics, a.title, a.art"
            " FROM track t JOIN album a USING (album_id) ORDER BY 1"
        ).fetchall()


def new_song(**change):
    song = {
        "title": "가끔",
        "artist": "Crush",
        "album": "가끔 - Single",
        "length": "4:23",
        "lyrics": "첫 줄\n둘째 줄",
        "art": base64.b64encode(JPEG).decode(),
    } | change
    return song


def test_listens_only_on_this_mac():
    assert api.HOST == "127.0.0.1"


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1:9999", "192.168.0.2:8433"])
def test_other_host_is_refused(client, host):
    assert client.get("/api/status", headers={"host": host}).status_code == 421


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "http://evil.example"},
        {"origin": "null"},
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},
    ],
)
def test_write_from_another_page_is_refused(client, headers):
    got = client.post("/api/verify", json={"track_ids": [1]}, headers=headers)
    assert got.status_code == 403


def test_form_post_is_refused(client):
    got = client.post("/api/keep", data={"word": "웬지"})
    assert got.status_code == 415


def test_same_page_may_write(ssd, client):
    got = client.post(
        "/api/verify",
        json={"track_ids": [99]},
        headers={"origin": BASE, "sec-fetch-site": "same-origin"},
    )
    assert got.status_code == 200 and got.json()["code"] == 1  # 없는 번호


def test_song_from_screen_equals_song_from_folder(ssd, box, client, capsys):
    root = box()
    shutil.copytree(root, ssd / "노래raw", ignore=lambda *_: ["SSD"])
    assert cli.main(["add", "--write"]) == 0
    from_folder = everything()
    with db.connect() as c:
        c.execute("DELETE FROM track")
        c.execute("DELETE FROM album")
    got = client.post("/api/songs", json=new_song())
    assert got.status_code == 200 and got.json()["did"] == "새로 넣음"
    assert everything() == from_folder


def test_screen_refuses_what_the_folder_refuses(ssd, box, client):
    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])
    got = client.post("/api/songs", json=new_song(length="4:30"))
    assert got.status_code == 400 and "초 다릅니다" in got.json()["detail"]
    got = client.post("/api/songs", json=new_song(art="!!"))
    assert got.status_code == 400
    assert everything() == []


def test_one_button_runs_to_the_end(ssd, box, client, monkeypatch, stamped):
    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", lambda: spelling(("둘째", "둘째")))
    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])
    assert client.post("/api/jobs/run", json={}).status_code == 200
    job = wait(client)
    assert job["code"] == 0 and job["problems"] == [] and "lines" not in job
    assert (ssd / "노래" / "Crush-가끔.mp3").is_file()
    assert client.post("/api/jobs/없는것", json={}).status_code == 404
    edits = client.get("/api/songs/1/edits")
    assert edits.status_code == 200 and isinstance(edits.json(), list)


def test_library_counts_and_art(ssd, box, client):
    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])
    cli.main(["add", "--write"])
    [song] = client.get("/api/songs").json()
    assert song["title"] == "가끔" and "lyrics" not in song
    assert client.get("/api/status").json() == {
        "songs": 1,
        "albums": 1,
        "artists": 1,
        "seconds": 263,
        "unverified": 1,
        "unpolished": 1,
        "review": 1,
    }
    got = client.get(song["art"])
    assert got.content == JPEG and got.headers["content-type"] == "image/jpeg"
    assert "immutable" in got.headers["cache-control"]
    detail = client.get(f"/api/songs/{song['id']}").json()
    assert detail["raw"] == "첫 줄\n둘째 줄" and detail["verified"] is False
    assert client.get("/api/review").json()["songs"][0]["id"] == song["id"]


def test_edit_by_number_keeps_one_song(ssd, box, client):
    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])
    cli.main(["add", "--write"])
    body = {"title": "가끔은", "artist": "Crush", "album": "가끔 - Single"}
    body |= {"length": "4:23", "lyrics": "첫 줄"}
    assert client.post("/api/songs/1", json=body).json()["did"] == "고침"
    assert [s["title"] for s in client.get("/api/songs").json()] == ["가끔은"]
    got = client.post("/api/songs/1", json=body | {"length": "4:30"})
    assert got.status_code == 400 and "초 다릅니다" in got.json()["detail"]
    assert client.post("/api/songs/9", json=body).status_code == 400


def test_dropped_mp3_never_overwrites(ssd, box, client):
    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])
    data = base64.b64encode(mp3(200)).decode()
    got = client.post(
        "/api/mp3", json={"artist": "아이유", "title": "밤편지", "data": data}
    )
    assert (
        got.json()["file"] == "아이유-밤편지.mp3"
        and round(got.json()["seconds"]) == 200
    )
    again = client.post(
        "/api/mp3", json={"artist": "Crush", "title": "가끔", "data": data}
    )
    assert again.status_code == 400 and "이미 있습니다" in again.json()["detail"]


def wait(client):
    for _ in range(200):
        job = client.get("/api/jobs/current").json()
        if job and job["code"] is not None:
            return job
        time.sleep(0.05)
    raise AssertionError("명령이 끝나지 않았다")


def test_add_screen_reads_the_mp3_length(ssd, box, client):
    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])
    got = client.get("/api/mp3", params={"artist": "Crush", "title": "가끔"}).json()
    assert got["file"] == "Crush-가끔.mp3" and round(got["seconds"]) == 263
    got = client.get("/api/mp3", params={"artist": "Crush", "title": "없는곡"}).json()
    assert got["seconds"] is None


def test_label_from_screen_goes_to_golden(ssd, client, tmp_path, monkeypatch):
    path = tmp_path / "words.tsv"
    monkeypatch.setattr(api.golden.read, "__defaults__", (path,))
    monkeypatch.setattr(api.golden.write, "__defaults__", (path,))
    got = client.post(
        "/api/label", json={"before": "몇일", "after": "며칠", "right": True}
    )
    assert got.json() == {"total": 1}
    assert path.read_text("utf-8") == "몇일\t며칠\t맞음\n"


def test_answers_are_collected_and_run_once(
    ssd, box, client, monkeypatch, stamped, tmp_path
):
    from mutagen.id3 import ID3

    path = tmp_path / "words.tsv"
    monkeypatch.setattr(api.golden.read, "__defaults__", (path,))
    monkeypatch.setattr(api.golden.write, "__defaults__", (path,))
    monkeypatch.setattr(cli, "serving", nullcontext)
    fixes = (("웬지", "왠지"), ("할께", "할게"))
    monkeypatch.setattr(cli, "ask_gemma", lambda: spelling(*fixes))
    monkeypatch.setattr(cli, "ask_judge", lambda: lambda before, after, line: "모름")
    shutil.copytree(
        box(words="오늘은 웬지 좋아\n내가 먼저 할께"),
        ssd / "노래raw",
        ignore=lambda *_: ["SSD"],
    )
    client.post("/api/jobs/run", json={})
    job = wait(client)
    assert job["code"] == 0 and job["stage"] == "mp3"
    song = ssd / "노래" / "Crush-가끔.mp3"
    assert "오늘은 왠지 좋아" in ID3(song).getall("USLT")[0].text
    words = client.get("/api/review").json()["words"]
    assert [(w["before"], w["after"]) for w in words] == [
        ("웬지", "왠지"),
        ("할께", "할게"),
    ]
    assert (
        words[0]["line"] == "오늘은 왠지 좋아"
        and client.get("/api/status").json()["review"] == 2
    )

    answers = [
        {"before": "웬지", "after": "왠지", "right": False},
        {"before": "할께", "after": "할게", "right": True},
    ]
    assert client.post("/api/review/words", json={"answers": answers}).json() == {
        "command": "undo"
    }
    job = wait(client)
    assert job["command"] == "undo" and job["code"] == 0
    assert "오늘은 웬지 좋아" in ID3(song).getall("USLT")[0].text
    assert "내가 먼저 할게" in ID3(song).getall("USLT")[0].text
    assert path.read_text("utf-8") == "웬지\t왠지\t틀림\n할께\t할게\t맞음\n"
    assert client.get("/api/review").json()["words"] == []
    right_only = [{"before": "a", "after": "b", "right": True}]
    got = client.post("/api/review/words", json={"answers": right_only})
    assert got.json() == {"command": None}


def test_progress_counts_songs_in_human_steps():
    job = api.Job("run")
    job.begin("lyrics", 3)
    for line in ("✓ 1/3 가 - 나", "✕ 2/3 다 - 라: 줄 수가 다릅니다", "✓ 3/3 마 - 바"):
        job.say(line)  # cli._lyrics가 내는 모양
    assert (job.stage, job.done, job.total) == ("lyrics", 3, 3)
    job.say("1/2 모름  웬지 → 왠지  (가 - 나)")
    assert (job.stage, job.done, job.total) == ("judge", 1, 2)
    assert job.view()["problems"] == ["다 - 라: 줄 수가 다릅니다"]


def test_answers_are_not_written_when_busy(ssd, client, monkeypatch, tmp_path):
    """다른 일이 돌아 거절되면 답도 적지 않는다. 그래야 다시 묻고 되돌릴 수 있다."""
    path = tmp_path / "words.tsv"
    monkeypatch.setattr(api.golden.read, "__defaults__", (path,))
    monkeypatch.setattr(api.golden.write, "__defaults__", (path,))
    gate = threading.Event()
    monkeypatch.setitem(api._STEPS, "mp3", lambda job: (gate.wait(5), 0)[1])
    assert client.post("/api/jobs/mp3", json={}).json() == {"command": "mp3"}
    answers = [{"before": "웬지", "after": "왠지", "right": False}]
    refused = client.post("/api/review/words", json={"answers": answers})
    gate.set()
    wait(client)
    assert refused.status_code == 409
    assert not path.exists() or path.read_text("utf-8") == ""


def test_terminal_and_screen_never_run_together(ssd, client, monkeypatch):
    """명령줄에서 돌린 일도 서버가 알고 거절한다. 거꾸로도 같다."""
    with db.one_at_a_time("명령줄의 lyrics"):
        refused = client.post("/api/jobs/mp3", json={})
        assert refused.status_code == 409
        assert "명령줄의 lyrics" in refused.json()["detail"]
    gate = threading.Event()
    monkeypatch.setitem(api._STEPS, "mp3", lambda job: (gate.wait(5), 0)[1])
    assert client.post("/api/jobs/mp3", json={}).json() == {"command": "mp3"}
    with pytest.raises(db.Busy), db.one_at_a_time("명령줄의 lyrics"):
        pass
    gate.set()
    wait(client)
    with db.one_at_a_time("명령줄의 lyrics"):  # 끝나면 다시 쓸 수 있다
        pass


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (RuntimeError("/Users/someone/secret: boom"), api.UNEXPECTED),
        (
            FileNotFoundError(2, "No such file", "/Users/someone/secret.mp3"),
            api.FILE_MISSING,
        ),
    ],
)
def test_job_error_shows_no_raw_text(ssd, client, monkeypatch, caplog, error, shown):
    def broken(job):
        raise error

    monkeypatch.setitem(api._STEPS, "mp3", broken)
    client.post("/api/jobs/mp3", json={})
    job = wait(client)
    text = str(job)
    assert shown in text and "secret" not in text
    assert "secret" in caplog.text  # 원문은 기록에만 남는다


def test_refused_song_shows_no_raw_text(ssd, box, client, monkeypatch, caplog):
    import sqlite3

    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])

    def refuse(conn, song):
        raise sqlite3.IntegrityError("CHECK constraint failed: track_secret_rule")

    monkeypatch.setattr(api, "save", refuse)
    got = client.post("/api/songs", json=new_song())
    assert got.status_code == 400
    assert got.json()["detail"] == api.DB_REFUSED
    assert "track_secret_rule" in caplog.text
