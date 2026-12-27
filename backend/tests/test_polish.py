"""줄 나누기와 맞춤법 시험. 가사는 모두 시험용으로 지어낸 글이다."""

import http.server
import json
import socket
import sys
import threading

import pytest
from fakes import answers, spelling

from ptah import gemma
from ptah.polish import Edit, NotPolished, polish, rebuild, spell
from ptah.sound import known_fix, same_sound

LONG = "창밖에 비가 내리면 우산도 없이 걷떤 그 골목길이 자꾸만 생각나"
LONG_OK = "창밖에 비가 내리면\n우산도 없이 걷던 그 골목길이\n자꾸만 생각나"


def never(prompt, text):
    raise AssertionError("부르면 안 된다")


# ── 맞춤법


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("않좋아", "안 좋아"),
        ("몇일", "며칠"),
        ("되", "돼"),
        ("웬지", "왠지"),
        ("안되요", "안 돼요"),
        ("구지", "굳이"),
        ("어떻해", "어떡해"),
        ("할께", "할게"),
        ("오랫만에", "오랜만에"),
        ("dont", "don't"),
    ],
)
def test_real_corrections_are_applied(before, after):
    r = spell(f"그날은 {before} 정말", spelling((before, after)))
    assert r.text == f"그날은 {after} 정말"
    assert [(e.before, e.after) for e in r.edits] == [(before, after)]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("바다", "하늘"),
        ("네가", "내가"),
        ("너를", "나를"),
        ("걸었어", "뛰었어"),
        ("그대", "당신"),
        ("사랑", "사람"),
        ("바램", "바람"),
        ("니가", "네가"),
        ("설레임", "설렘"),
        ("않고", "안고"),
        ("좋아", "좋아?"),
    ],
)
def test_word_swaps_are_reverted(before, after):
    r = spell(f"그날은 {before} 정말", spelling((before, after)))
    assert r.text == f"그날은 {before} 정말"
    assert [(e.before, e.after) for e in r.rejected] == [(before, after)]


def test_added_and_dropped_words_are_reverted():
    assert spell("비가 내려", answers("비가 많이 내려")).text == "비가 내려"
    assert spell("비가 많이 내려", answers("비가 내려")).text == "비가 많이 내려"


def test_good_edit_survives_next_to_bad_one():
    r = spell("바다 그리고 않좋아", spelling(("바다", "하늘"), ("않좋아", "안 좋아")))
    assert r.text == "바다 그리고 안 좋아"


def test_line_count_must_match():
    assert spell("첫 줄\n둘째 줄", answers("첫 줄", "첫 줄\n둘째 줄")).text
    with pytest.raises(NotPolished):
        spell("첫 줄\n둘째 줄", answers("첫 줄", "첫 줄", "첫 줄"))


def test_blank_line_may_not_move():
    with pytest.raises(NotPolished):
        spell("가\n\n나", answers(*["가\n나\n나"] * 3))


def test_kept_words():
    r = spell("웬지 좋아", spelling(("웬지", "왠지")), keep=["웬지"])
    assert r.text == "웬지 좋아"


def test_polish_does_both_and_skips_instrumental():
    assert polish(LONG, spelling(("걷떤", "걷던"))).text == LONG_OK
    assert polish(" \n ", never).text == ""


def test_model_does_not_decide_spacing():
    r = polish("너를 만난게 어제 같은데\n벌써 겨울이 왔어", spelling(("벌써", "벌 써")))
    assert r.text == "너를 만난 게 어제 같은데\n벌써 겨울이 왔어"
    assert r.edits == r.rejected == []


def test_spacing_is_fixed_again_after_letters():
    r = polish("오늘도 네가 보고시퍼", spelling(("보고시퍼", "보고싶어")))
    assert r.text == "오늘도 네가 보고 싶어"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("할수있어", "할 수 있어"),
        ("설겆이", "설거지"),
        ("금새", "금세"),
        ("다쳐", "다처"),
        ("싫은", "실은"),
        ("못해", "못 해"),
        ("않하고", "안 하고"),
        ("이예요", "이에요"),
        ("곰곰히", "곰곰이"),
        ("햇어", "했어"),
        ("갈꺼야", "갈 거야"),
        ("갈 거에요", "갈 거예요"),
    ],
)
def test_same_sound(before, after):
    assert same_sound(before, after)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("안해", "안에"),
        ("울어", "웃어"),
        ("잊어", "잃어"),
        ("넌", "너는"),
        ("거야", "것이야"),
        ("있는", "잊은"),
        ("밤", "방"),
    ],
)
def test_other_sound(before, after):
    assert not same_sound(before, after)


# ── Ollama


@pytest.fixture
def server(monkeypatch):
    seen = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers["Content-Length"])
            seen["body"] = json.loads(self.rfile.read(size))
            self.send_response(seen.get("status", 200))
            self.end_headers()
            self.wfile.write(json.dumps(seen["reply"]).encode())

        def log_message(self, format, *args):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(gemma, "URL", f"http://127.0.0.1:{httpd.server_port}")
    yield seen
    httpd.shutdown()
    httpd.server_close()


def test_ask_gemma(server):
    server["reply"] = {"message": {"content": "답"}, "done_reason": "stop"}
    assert gemma.ask_gemma()("지시", "가사") == "답"
    assert server["body"]["options"]["temperature"] == 0
    assert [m["content"] for m in server["body"]["messages"]] == ["지시", "가사"]


def test_cut_answer_is_refused(server):
    server["reply"] = {"message": {"content": "반"}, "done_reason": "length"}
    with pytest.raises(gemma.ModelOff):
        gemma.ask_gemma()("지시", "가사")


def test_missing_model_is_reported(server):
    server.update(status=404, reply={"error": "model not found"})
    with pytest.raises(gemma.ModelOff, match="404"):
        gemma.ask_gemma()("지시", "가사")


FAKE_OLLAMA = """#!{python}
import http.server, os, pathlib, signal, sys
pathlib.Path({log!r}).write_text("켜짐")
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"{{}}")
    def log_message(self, *a): pass
def stop(*a):
    pathlib.Path({log!r}).write_text("꺼짐"); os._exit(0)
signal.signal(signal.SIGTERM, stop)
http.server.HTTPServer(("127.0.0.1", {port}), H).serve_forever()
"""


def test_server_runs_only_while_used(monkeypatch, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log = tmp_path / "log"
    fake = tmp_path / "ollama"
    fake.write_text(
        FAKE_OLLAMA.format(python=sys.executable, log=str(log), port=port),
        encoding="utf-8",
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(gemma, "URL", f"http://127.0.0.1:{port}")
    with gemma.serving():
        assert log.read_text(encoding="utf-8") == "켜짐"
        log.write_text("그대로", encoding="utf-8")
        with gemma.serving():  # 이미 켜져 있으면 새로 켜지도 끄지도 않는다
            pass
        assert log.read_text(encoding="utf-8") == "그대로"
    assert log.read_text(encoding="utf-8") == "꺼짐"


def test_missing_ollama_is_reported(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(gemma, "URL", "http://127.0.0.1:9")
    with pytest.raises(gemma.ModelOff, match="ollama가 없"), gemma.serving():
        pass


def test_server_off(monkeypatch):
    monkeypatch.setattr(gemma, "URL", "http://127.0.0.1:9")
    with pytest.raises(gemma.ModelOff, match="연결"):
        gemma.ask_gemma()("지시", "가사")


def test_ask_judge(server):
    server["reply"] = {
        "message": {"content": '{"verdict": "틀림"}'},
        "done_reason": "stop",
    }
    assert gemma.ask_judge()("웬지", "왠지", "왠지 좋아") == "틀림"
    assert server["body"]["model"] == gemma.JUDGE != gemma.MODEL
    assert "왠지 좋아" in server["body"]["messages"][1]["content"]
    server["reply"] = {}
    gemma.unload("m")
    assert server["body"] == {"model": "m", "keep_alive": 0}


def test_rebuild_reapplies_spelling_without_the_model():
    """모델이 고친 글자를 다시 쓰고 띄어쓰기와 줄은 지금 규칙으로 만든다."""
    raw = "오늘은 웬지 좋아 너와 함께\n it is time to go home\n그래도 할수 있어 정말로"
    edits = [Edit(1, "웬지", "왠지"), Edit(2, "i", "I"), Edit(9, "할수", "할수")]
    out = rebuild(raw, edits)
    assert (
        out.text
        == "오늘은 왠지 좋아 너와 함께\nit is time to go home\n그래도 할 수 있어 정말로"
    )
    assert [(e.line_no, e.before) for e in out.edits] == [(1, "웬지"), (3, "할수")]
    assert out.rejected == [Edit(2, "i", "I")]  # 낱말 가운데는 바꾸지 않는다


def test_rebuild_checks_edits_again():
    """막는 기준으로 다시 본다. 소리가 바뀌는 고침과 지킬 말은 쓰지 않는다."""
    out = rebuild(
        "오늘은 웬지 좋아\n널 잊어",
        [Edit(1, "웬지", "왠지"), Edit(2, "잊어", "잃어")],
        ["웬지"],
    )
    assert out.text == "오늘은 웬지 좋아\n널 잊어"
    assert out.edits == []


@pytest.mark.parametrize(
    ("before", "after", "sure"),
    [
        ("거에요", "거예요", True),
        ("않하고", "안 하고", True),
        ("몇일", "며칠", True),
        ("않네", "안네", False),  # 않다의 활용일 수 있다
        ("웬지", "왠지", False),  # 판정자가 본다
    ],
)
def test_known_fix(before, after, sure):
    assert known_fix(before, after) is sure
