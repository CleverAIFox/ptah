"""화면 서버 시험. 같은 맥 안의 요청만 받고, 명령줄과 같은 함수로 같은 결과를 낸다."""

import base64
import shutil
import time
from contextlib import nullcontext

import pytest
from fakes import JPEG, spelling
from fastapi.testclient import TestClient

from ptah import api, cli, db

T = "ptah_test"
BASE = "http://127.0.0.1:8433"


@pytest.fixture
def ssd(pg, monkeypatch):
    """서버가 시험 DB와 임시 SSD를 쓰게 한다."""
    real = db.connect
    monkeypatch.setattr(db, "connect", lambda dbname=T: real(T))
    monkeypatch.setattr(db.backup, "__defaults__", (T,))
    monkeypatch.setattr(db.prepare, "__defaults__", (T,))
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
    assert job["code"] == 0 and "만듦 1" in "\n".join(job["lines"])
    assert (ssd / "노래" / "Crush-가끔.mp3").is_file()
    assert client.post("/api/jobs/없는것", json={}).status_code == 404
    edits = client.get("/api/songs/1/edits")
    assert edits.status_code == 200 and isinstance(edits.json(), list)


def test_songs_needing_a_look_come_first(ssd, box, client):
    shutil.copytree(box(), ssd / "노래raw", ignore=lambda *_: ["SSD"])
    cli.main(["add", "--write"])
    [song] = client.get("/api/songs").json()
    assert song["verified"] is False and song["title"] == "가끔"
    assert client.get("/api/status").json() == {
        "songs": 1,
        "unverified": 1,
        "unpolished": 1,
    }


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


def test_one_undo_brings_the_word_back_and_rewrites_the_mp3(
    ssd, box, client, monkeypatch, stamped
):
    from mutagen.id3 import ID3

    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", lambda: spelling(("웬지", "왠지")))
    monkeypatch.setattr(cli, "ask_judge", lambda: lambda before, after, line: "맞음")
    shutil.copytree(
        box(words="오늘은 웬지 좋아\n내가 먼저 갈게"),
        ssd / "노래raw",
        ignore=lambda *_: ["SSD"],
    )
    client.post("/api/jobs/run", json={})
    assert wait(client)["code"] == 0
    song = ssd / "노래" / "Crush-가끔.mp3"
    assert "오늘은 왠지 좋아" in ID3(song).getall("USLT")[0].text

    client.post("/api/keep", json={"word": "웬지"})
    job = wait(client)
    assert job["command"] == "undo" and job["code"] == 0
    assert "오늘은 웬지 좋아" in ID3(song).getall("USLT")[0].text
    [edit] = client.get("/api/songs/1/edits").json()
    assert edit["before"] == "웬지" and edit["applied"] is False
