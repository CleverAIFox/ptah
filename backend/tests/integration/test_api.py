"""화면 서버 시험. 같은 맥 안의 요청만 받고, 명령줄과 같은 함수로 같은 결과를 낸다."""

import io
import logging
import os
import threading
import time
from contextlib import nullcontext

import pytest
from fakes import JPEG, PNG, files, spelling
from fastapi.testclient import TestClient
from mutagen.id3 import ID3

from ptah import api, cli, cloud, export
from ptah.turn import Busy, one_at_a_time

BASE = "http://127.0.0.1:8433"
REFUSED = "같은 곡이 이미 있거나 적은 값이 규칙에 맞지 않아 넣지 않았어요"


@pytest.fixture(autouse=True)
def golden_file(tmp_path, monkeypatch):
    """골든셋은 임시 파일에 쓴다. 저장소의 골든셋은 건드리지 않는다."""
    path = tmp_path / "words.tsv"
    monkeypatch.setattr(api.golden.read, "__defaults__", (path,))
    monkeypatch.setattr(api.golden.write, "__defaults__", (path,))
    return path


@pytest.fixture
def client():
    return TestClient(api.create_app(8433), base_url=BASE)


@pytest.fixture
def picks(monkeypatch):
    """맥의 파일 창이 돌려줄 파일. 창은 띄우지 않는다."""
    chosen: list = []
    monkeypatch.setattr(api, "choose_files", lambda prompt, many=True: list(chosen))
    return chosen


def everything(store):
    rows = []
    for r in store.rows("songs"):
        s = store.one("song", track_id=r["track_id"])
        rows.append(
            tuple(
                s[k]
                for k in (
                    "track_id",
                    "artist",
                    "title",
                    "duration_ms",
                    "source",
                    "lyrics_raw",
                    "lyrics",
                    "album",
                    "art_key",
                    "mp3_key",
                    "sound_sha256",
                )
            )
        )
    return rows


def one_song(**change):
    return {
        "title": "말랑",
        "artist": "Tokki",
        "album": "말랑 - Single",
        "length": "4:23",
        "source": "애플",
        "lyrics": "첫 줄\n둘째 줄",
    } | change


def wait(client):
    for _ in range(400):
        job = client.get("/api/jobs/current").json()
        if job and job["code"] is not None:
            return job
        time.sleep(0.05)
    raise AssertionError("일이 끝나지 않았다")


def mp3_and_art(root):
    return [root / "Tokki-말랑.mp3", root / "말랑 - Single.jfif"]


# ── 같은 맥, 같은 페이지, JSON만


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
    got = client.post("/api/verify", data={"track_ids": "1"})
    assert got.status_code == 415
    plain = client.post(
        "/api/ingest/paste",
        content='{"kind": "list", "text": "x"}',
        headers={"Content-Type": "text/plain"},
    )
    assert plain.status_code == 415


def test_same_page_may_write(store, client):
    got = client.post(
        "/api/verify",
        json={"track_ids": [99]},
        headers={"origin": BASE, "sec-fetch-site": "same-origin"},
    )
    assert got.status_code == 200 and got.json()["code"] == 1  # 없는 번호


# ── 노래 넣기: 화면과 명령줄은 같은 함수를 부른다


def test_song_from_screen_equals_song_from_terminal(
    store, reset, box, client, picks, capsys
):
    root = box()
    assert cli.main(["add", *map(str, files(root)), "--write"]) == 0
    from_terminal = everything(store)
    reset()
    assert everything(store) == []
    client.post("/api/ingest/one", json=one_song())  # 네 칸과 붙여 넣은 가사
    picks[:] = mp3_and_art(root)  # 그림과 mp3는 파일 창에서 고른다
    plan = client.post("/api/ingest/choose", json={}).json()
    [song] = plan["songs"]
    assert song["problems"] == [] and song["lyrics"] == "말랑 가사"
    assert client.post("/api/jobs/ingest", json={}).json() == {"command": "ingest"}
    job = wait(client)
    assert (job["code"], job["problems"], job["over"]) == (0, [], False)
    assert everything(store) == from_terminal
    assert client.get("/api/ingest").json()["songs"] == []  # 넣으면 비운다


def test_screen_and_terminal_call_the_same_ingest(
    store, box, client, picks, monkeypatch
):
    called = []
    real = cli.ingest

    def spy(basket, write, *args, **kw):
        called.append(write)
        return real(basket, write, *args, **kw)

    monkeypatch.setattr(cli, "ingest", spy)
    picks[:] = files(box())
    client.post("/api/ingest/choose", json={})
    client.post("/api/jobs/ingest", json={})
    assert wait(client)["code"] == 0
    assert called == [True]


def test_txt_lyrics_for_one_song(store, box, client, picks):
    root = box()
    client.post("/api/ingest/one", json=one_song(lyrics=""))
    picks[:] = [*mp3_and_art(root), root / "말랑.txt"]
    [song] = client.post("/api/ingest/choose", json={}).json()["songs"]
    assert (song["lyrics"], song["problems"]) == ("말랑.txt", [])
    client.post("/api/jobs/ingest", json={})
    assert wait(client)["code"] == 0
    assert store.one("song", track_id=1)["lyrics_raw"] == "첫 줄\n둘째 줄"


def test_screen_refuses_what_the_terminal_refuses(store, box, client, picks):
    root = box()
    client.post("/api/ingest/one", json=one_song(length="4:30"))
    picks[:] = mp3_and_art(root)
    [song] = client.post("/api/ingest/choose", json={}).json()["songs"]
    assert "적은 길이와 mp3 길이가 7.0초 달라요" in song["problems"]
    got = client.post("/api/jobs/ingest", json={})
    assert got.status_code == 400
    assert got.json() == {"detail": "안 맞는 곡이 있어요. 아직 넣지 않았어요"}
    for bad in ({"length": "4.30"}, {"title": " "}):
        got = client.post("/api/ingest/one", json=one_song(**bad))
        assert got.status_code == 400 and got.json()["detail"]
    assert everything(store) == [] and store.usage()["files"] == 0
    assert client.get("/api/jobs/current").json() is None


def test_empty_basket_is_not_ingested(store, client):
    got = client.post("/api/jobs/ingest", json={})
    assert got.status_code == 400


def test_plan_reads_the_mp3_length_and_shows_refused_files(store, box, client, picks):
    root = box()
    (root / "소리.wav").write_bytes(b"RIFF")
    picks[:] = files(root)
    plan = client.post("/api/ingest/choose", json={}).json()
    [song] = plan["songs"]
    assert song["mp3"] == "Tokki-말랑.mp3" and song["mp3Seconds"] == 263.0
    assert song["exists"] is False
    assert plan["refused"] == [
        {"name": "소리.wav", "why": "mp3, txt, jpg, png만 받아요"}
    ]
    assert {f["kind"] for f in plan["files"]} == {"list", "lyrics", "mp3", "art"}
    picks[:] = []  # 창에서 취소하면 그대로다
    again = client.post("/api/ingest/choose", json={}).json()
    assert again == plan


def test_unreadable_file_on_screen_is_a_reason(store, box, client, picks):
    root = box()
    os.chmod(root / "말랑.txt", 0)
    try:
        picks[:] = files(root)
        got = client.post("/api/ingest/choose", json={})
    finally:
        os.chmod(root / "말랑.txt", 0o644)
    assert got.status_code == 200
    [refused] = got.json()["refused"]
    assert refused["name"] == "말랑.txt" and "읽을 수 없어요" in refused["why"]
    assert client.post("/api/jobs/ingest", json={}).status_code == 400


def test_paste_assign_fix_and_remove(store, box, client, picks):
    root = box(mp3_name="녹음 0001", text=None)
    picks[:] = [root / "녹음 0001.mp3", root / "말랑 - Single.jfif"]
    client.post("/api/ingest/choose", json={})
    client.post(
        "/api/ingest/paste",
        json={"kind": "list", "text": "말랑/Tokki//말랑 - Single///9:23"},
    )
    plan = client.post(
        "/api/ingest/paste", json={"kind": "lyrics", "text": "[말랑/Tokki]\n붙인 가사"}
    ).json()
    [song] = plan["songs"]
    assert "mp3가 없어요. 파일 이름은 `가수-곡명.mp3`예요" in song["problems"]
    [loose] = [f for f in plan["files"] if f["unused"]]
    plan = client.post(
        "/api/ingest/assign", json={"file": loose["id"], "song": song["key"]}
    ).json()
    assert "초 달라요" in plan["songs"][0]["problems"][0]
    fixed = one_song() | {"song": song["key"]}
    del fixed["lyrics"]
    plan = client.post("/api/ingest/fix", json=fixed).json()
    assert plan["songs"][0]["problems"] == []
    assert (
        client.post(
            "/api/ingest/assign", json={"file": "없음", "song": "x"}
        ).status_code
        == 400
    )
    client.post("/api/jobs/ingest", json={})
    assert wait(client)["code"] == 0
    assert store.one("song", track_id=1)["lyrics_raw"] == "붙인 가사"

    client.post(
        "/api/ingest/paste", json={"kind": "list", "text": "다른/곡//앨범///3:00"}
    )
    plan = client.get("/api/ingest").json()
    [other] = plan["songs"]
    plan = client.post("/api/ingest/remove", json={"song": other["key"]}).json()
    assert plan["songs"] == []
    [pasted] = plan["files"]
    plan = client.post("/api/ingest/remove-file", json={"file": pasted["id"]}).json()
    assert plan["files"] == []
    version = plan["version"]
    assert client.post("/api/ingest/clear", json={}).json()["version"] > version


def test_existing_song_is_marked(store, box, client, picks):
    root = box()
    cli.main(["add", *map(str, files(root)), "--write"])
    picks[:] = files(root)
    [song] = client.post("/api/ingest/choose", json={}).json()["songs"]
    assert song["exists"] is True


# ── 보관함, 고치기


def test_library_counts_and_art(store, box, client):
    cli.main(["add", *map(str, files(box())), "--write"])
    [song] = client.get("/api/songs").json()
    assert song["title"] == "말랑" and "lyrics" not in song and song["done"] is False
    status = client.get("/api/status").json()
    usage = status.pop("usage")
    assert status == {
        "songs": 1,
        "albums": 1,
        "artists": 1,
        "seconds": 263,
        "unverified": 1,
        "unpolished": 1,
        "review": 1,
    }
    assert usage == {
        "bytes": store.usage()["bytes"],
        "warn": 9_000_000_000,
        "block": 9_800_000_000,
    }
    got = client.get(song["art"])
    assert got.content == JPEG and got.headers["content-type"] == "image/jpeg"
    assert "immutable" in got.headers["cache-control"]
    assert client.get("/api/art/99").status_code == 404
    detail = client.get(f"/api/songs/{song['id']}").json()
    assert detail["raw"] == "첫 줄\n둘째 줄" and detail["verified"] is False
    assert detail["source"] == "애플"
    assert client.get("/api/songs/99").status_code == 404
    assert client.get("/api/review").json()["songs"][0]["id"] == song["id"]
    assert client.get("/api/unverified").json() == [
        {"id": 1, "line": "말랑/Tokki//말랑 - Single///4:23////애플"}
    ]


def edit_body(**change):
    return {
        "title": "말랑은",
        "artist": "Tokki",
        "album": "말랑 - Single",
        "length": "4:23",
        "source": "애플",
        "lyrics": "첫 줄",
    } | change


def test_edit_by_number_keeps_one_song(store, box, client):
    cli.main(["add", *map(str, files(box())), "--write"])
    assert client.post("/api/songs/1", json=edit_body()).json()["did"] == "고침"
    assert [s["title"] for s in client.get("/api/songs").json()] == ["말랑은"]
    got = client.post("/api/songs/1", json=edit_body(length="4:30"))
    assert got.status_code == 400 and "초 달라요" in got.json()["detail"]
    got = client.post("/api/songs/9", json=edit_body())
    assert got.status_code == 400 and "없는 곡" in got.json()["detail"]


def test_edit_with_new_art_opens_the_file_window(store, box, client, picks, tmp_path):
    cli.main(["add", *map(str, files(box())), "--write"])
    body = edit_body(title="말랑", lyrics="첫 줄\n둘째 줄", newArt=True)
    assert client.post("/api/songs/1", json=body).json() == {"did": "그대로"}  # 취소
    picture = tmp_path / "새 그림.png"
    picture.write_bytes(PNG)
    picks[:] = [picture]
    assert client.post("/api/songs/1", json=body).json() == {"did": "고침"}
    [song] = client.get("/api/songs").json()
    assert client.get(song["art"]).content == PNG


def test_edit_waits_for_the_turn(store, box, client):
    cli.main(["add", *map(str, files(box())), "--write"])
    with one_at_a_time("명령줄의 lyrics"):
        got = client.post("/api/songs/1", json=edit_body())
    assert got.status_code == 409 and "명령줄의 lyrics" in got.json()["detail"]


# ── 일: 한 단추로 끝까지, 진행, 멈춤


def test_one_button_runs_to_the_end(store, box, client, picks, monkeypatch, stamped):
    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", lambda: spelling(("둘째", "둘째")))
    picks[:] = files(box())
    client.post("/api/ingest/choose", json={})
    assert client.post("/api/jobs/run", json={}).status_code == 200
    job = wait(client)
    assert job["code"] == 0 and job["problems"] == [] and "lines" not in job
    assert [s["done"] for s in client.get("/api/songs").json()] == [True]
    assert [i.name for i in export.finished(store)] == ["Tokki-말랑.mp3"]
    assert client.post("/api/jobs/없는것", json={}).status_code == 404
    edits = client.get("/api/songs/1/edits")
    assert edits.status_code == 200 and isinstance(edits.json(), list)


def test_label_from_screen_goes_to_golden(client, golden_file):
    got = client.post(
        "/api/label", json={"before": "몇일", "after": "며칠", "right": True}
    )
    assert got.json() == {"total": 1}
    assert golden_file.read_text("utf-8") == "몇일\t며칠\t맞음\n"


def finished_tags(store):
    [item] = export.finished(store)
    return ID3(io.BytesIO(store.get(item.key))).getall("USLT")[0].text


def test_answers_are_collected_and_run_once(
    store, box, client, picks, monkeypatch, stamped, golden_file
):
    monkeypatch.setattr(cli, "serving", nullcontext)
    fixes = (("웬지", "왠지"), ("할께", "할게"))
    monkeypatch.setattr(cli, "ask_gemma", lambda: spelling(*fixes))
    monkeypatch.setattr(cli, "ask_judge", lambda: lambda before, after, line: "모름")
    picks[:] = files(box(words="오늘은 웬지 좋아\n내가 먼저 할께"))
    client.post("/api/ingest/choose", json={})
    client.post("/api/jobs/run", json={})
    job = wait(client)
    assert job["code"] == 0 and job["stage"] == "mp3 만드는 중"
    assert "오늘은 왠지 좋아" in finished_tags(store)
    words = client.get("/api/review").json()["words"]
    assert [(w["before"], w["after"]) for w in words] == [
        ("웬지", "왠지"),
        ("할께", "할게"),
    ]
    assert (
        words[0]["line"] == "오늘은 왠지 좋아" and words[0]["where"] == "Tokki · 말랑"
    )
    assert client.get("/api/status").json()["review"] == 2

    answers = [
        {"before": "웬지", "after": "왠지", "right": False},
        {"before": "할께", "after": "할게", "right": True},
    ]
    assert client.post("/api/review/words", json={"answers": answers}).json() == {
        "command": "words"
    }
    job = wait(client)
    assert job["command"] == "words" and job["code"] == 0
    assert "오늘은 웬지 좋아" in finished_tags(store)
    assert "내가 먼저 할게" in finished_tags(store)
    assert golden_file.read_text("utf-8") == "웬지\t왠지\t틀림\n할께\t할게\t맞음\n"
    assert client.get("/api/review").json()["words"] == []
    right_only = [{"before": "a", "after": "b", "right": True}]
    got = client.post("/api/review/words", json={"answers": right_only})
    assert got.json() == {"command": None}


def test_progress_is_counted_in_human_steps():
    job = api.Job("run")
    job.begin("가사 다듬는 중", 3)
    lines = ("✓ 1/3 가 - 나", "✕ 2/3 다 - 라: 줄 수가 다릅니다", "✓ 3/3 마 - 바")
    for no, (name, line) in enumerate(
        zip(("가 - 나", "다 - 라", "마 - 바"), lines, strict=True), 1
    ):
        job.progress(name, no, 3)
        job.say(line)  # cli._lyrics가 내는 모양
    assert (job.stage, job.current, job.done, job.total) == (
        "가사 다듬는 중",
        "마 - 바",
        3,
        3,
    )
    job.say("1/2 모름  웬지 → 왠지  (가 - 나)")
    view = job.view()
    assert view["problems"] == [
        "다 - 라: 줄 수가 다릅니다"
    ]  # 몇 번째인지는 빼고 보인다
    assert "lines" not in view
    job.begin("mp3 만드는 중")
    assert (job.current, job.done, job.total) == ("", 0, None)


def test_answers_are_not_written_when_busy(store, client, monkeypatch, golden_file):
    """다른 일이 돌아 거절되면 답도 적지 않는다. 그래야 다시 묻고 되돌릴 수 있다."""
    gate = threading.Event()
    monkeypatch.setitem(api._STEPS, "lyrics", lambda job, over: (gate.wait(5), 0)[1])
    assert client.post("/api/jobs/lyrics", json={}).json() == {"command": "lyrics"}
    answers = [{"before": "웬지", "after": "왠지", "right": False}]
    refused = client.post("/api/review/words", json={"answers": answers})
    gate.set()
    wait(client)
    assert refused.status_code == 409
    assert not golden_file.exists() or golden_file.read_text("utf-8") == ""


def test_terminal_and_screen_never_run_together(client, monkeypatch):
    """명령줄에서 돌린 일도 서버가 알고 거절한다. 거꾸로도 같다."""
    with one_at_a_time("명령줄의 lyrics"):
        refused = client.post("/api/jobs/lyrics", json={})
        assert refused.status_code == 409
        assert "명령줄의 lyrics" in refused.json()["detail"]
    gate = threading.Event()
    monkeypatch.setitem(api._STEPS, "lyrics", lambda job, over: (gate.wait(5), 0)[1])
    assert client.post("/api/jobs/lyrics", json={}).json() == {"command": "lyrics"}
    with pytest.raises(Busy), one_at_a_time("명령줄의 lyrics"):
        pass
    again = client.post("/api/jobs/lyrics", json={})
    assert again.status_code == 409  # 화면에서도 한 번에 하나
    gate.set()
    wait(client)
    with one_at_a_time("명령줄의 lyrics"):  # 끝나면 다시 쓸 수 있다
        pass


def test_stop_stops_between_songs(client, monkeypatch):
    started = threading.Event()

    def slow(job, over):
        started.set()
        for _ in range(100):
            cli._stop_here()
            time.sleep(0.02)
        return 0

    monkeypatch.setitem(api._STEPS, "lyrics", slow)
    assert client.post("/api/jobs/stop", json={}).json() == {"stopping": False}
    client.post("/api/jobs/lyrics", json={})
    assert started.wait(5)
    assert client.post("/api/jobs/stop", json={}).json() == {"stopping": True}
    job = wait(client)
    assert job["code"] == 1 and job["problems"] == []


# ── 화면에는 우리 말만 보인다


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
def test_job_error_shows_no_raw_text(client, monkeypatch, caplog, error, shown):
    def broken(job, over):
        raise error

    monkeypatch.setitem(api._STEPS, "lyrics", broken)
    client.post("/api/jobs/lyrics", json={})
    job = wait(client)
    text = str(job)
    assert shown in text and "secret" not in text
    assert "secret" in caplog.text  # 원문은 기록에만 남는다


def test_refused_song_shows_no_raw_text(store, box, client, picks, caplog):
    """Worker가 거부한 까닭(D1의 원문)은 화면에 가지 않는다."""
    caplog.set_level(logging.INFO, "ptah")
    root = box(
        line="가\u200b끔/Tokki//말랑 - Single///4:23",
        mp3_name="Tokki-가\u200b끔",
        text="가\u200b끔",
    )
    picks[:] = files(root)
    client.post("/api/ingest/choose", json={})
    client.post("/api/jobs/ingest", json={})
    job = wait(client)
    assert job["code"] == 1
    assert job["problems"] == ["Tokki - 가\u200b끔: " + REFUSED]
    [detail] = [r.args[1] for r in caplog.records if "거부함" in r.msg]  # type: ignore[index]
    assert detail and str(detail) not in str(job)


# ── 인터넷이 없을 때, 한도를 넘을 때


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/status", None),
        ("GET", "/api/songs", None),
        ("GET", "/api/songs/1", None),
        ("GET", "/api/art/1", None),
        ("GET", "/api/review", None),
        ("GET", "/api/ingest", None),
        ("POST", "/api/ingest/paste", {"kind": "list", "text": "가/나//다///3:00"}),
        ("POST", "/api/jobs/ingest", {}),
        ("POST", "/api/verify", {"track_ids": [1]}),
        ("POST", "/api/songs/1", edit_body()),
    ],
)
def test_offline_is_503_and_nothing_crashes(client, method, path, body):
    """PTAH_URL은 아무도 듣지 않는 자리다(conftest)."""
    got = client.request(method, path, json=body)
    assert got.status_code == 503
    assert got.json() == {"offline": True, "detail": "인터넷에 연결되지 않았어요"}


def test_job_that_goes_offline_says_so(store, box, client, picks, monkeypatch):
    picks[:] = files(box())
    client.post("/api/ingest/choose", json={})
    monkeypatch.setenv("PTAH_URL", "http://127.0.0.1:9")
    assert client.post("/api/jobs/ingest", json={}).status_code == 503
    monkeypatch.setattr(cli, "known", lambda store: set())  # 계획은 본 뒤에 끊긴다
    client.post("/api/jobs/ingest", json={})
    job = wait(client)
    assert (job["code"], job["problems"], job["over"]) == (
        1,
        ["인터넷에 연결되지 않았어요"],
        False,
    )


def test_over_the_limit_stops_until_allowed(store, box, client, picks, monkeypatch):
    real = cloud.Store.usage
    monkeypatch.setattr(
        cloud.Store, "usage", lambda self: real(self) | {"bytes": 9_800_000_000}
    )
    picks[:] = files(box())
    client.post("/api/ingest/choose", json={})
    client.post("/api/jobs/ingest", json={})
    job = wait(client)
    assert (job["code"], job["over"]) == (1, True)
    assert job["problems"] == [cloud.OVER]
    assert store.one("status")["songs"] == 0 and real(store)["files"] == 0
    assert client.get("/api/ingest").json()["songs"]  # 바구니는 그대로다
    client.post("/api/jobs/ingest", json={"over": True})  # "넘겨도 돼요"
    job = wait(client)
    assert (job["code"], job["over"]) == (0, False)
    assert store.one("status")["songs"] == 1


def test_over_from_the_worker_is_shown_the_same_way(
    store, box, client, picks, monkeypatch
):
    real = cloud.Store.put

    def put(self, path, *, over=False):
        if not over:
            raise cloud.Over(cloud.OVER)
        return real(self, path, over=over)

    monkeypatch.setattr(cloud.Store, "put", put)
    picks[:] = files(box())
    client.post("/api/ingest/choose", json={})
    client.post("/api/jobs/ingest", json={})
    assert wait(client)["over"] is True
    client.post("/api/jobs/ingest", json={"over": True})
    assert wait(client)["code"] == 0


# ── 내보내기


def test_export_from_screen(store, box, client, monkeypatch, stamped, tmp_path):
    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", lambda: spelling())
    cli.main(["run", *map(str, files(box()))])
    folder = tmp_path / "내보낼 곳"
    folder.mkdir()
    (folder / "Tokki-말랑.mp3").write_bytes(b"mine")
    monkeypatch.setattr(api, "choose_folder", lambda prompt: None)
    assert client.post("/api/export/check", json={"all": True}).json() == {
        "folder": None,
        "songs": 0,
        "existing": [],
    }
    monkeypatch.setattr(api, "choose_folder", lambda prompt: str(folder))
    assert client.post("/api/export/check", json={"all": True}).json() == {
        "folder": str(folder),
        "songs": 1,
        "existing": ["Tokki-말랑.mp3"],
    }
    assert client.post("/api/export/check", json={"ids": [9]}).json()["songs"] == 0
    body = {"all": True, "folder": str(folder), "overwrite": False}
    assert client.post("/api/jobs/export", json=body).json() == {"command": "export"}
    job = wait(client)
    assert (job["code"], job["stage"], job["done"], job["total"]) == (
        0,
        "내보내는 중",
        1,
        1,
    )
    assert (folder / "Tokki-말랑.mp3").read_bytes() == b"mine"
    client.post("/api/jobs/export", json=body | {"overwrite": True})
    assert wait(client)["code"] == 0
    [item] = export.finished(store)
    assert cloud.sha256_file(folder / "Tokki-말랑.mp3") == item.key
    assert [p.name for p in folder.iterdir()] == ["Tokki-말랑.mp3"]


def test_export_problems_are_our_words(
    store, box, client, monkeypatch, stamped, tmp_path
):
    body = {"all": True, "folder": str(tmp_path / "없음"), "overwrite": False}
    client.post("/api/jobs/export", json=body)
    job = wait(client)
    assert (job["code"], job["problems"]) == (1, ["내보낼 완성 mp3가 없어요"])
    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", lambda: spelling())
    cli.main(["run", *map(str, files(box()))])
    client.post("/api/jobs/export", json=body)
    job = wait(client)
    assert (job["code"], job["problems"]) == (
        1,
        ["고른 폴더가 없어요. 다시 골라 주세요"],
    )


def test_mp3_keys_are_not_sent_to_the_screen(store, box, client):
    """화면은 mp3를 받지 않는다. 앨범아트만 이 서버를 거쳐 받는다."""
    cli.main(["add", *map(str, files(box())), "--write"])
    for path in ("/api/songs", "/api/songs/1", "/api/review"):
        assert "mp3_key" not in client.get(path).text
