"""명령줄로 처음부터 끝까지. 원본은 로컬 Worker에 있고, 이 맥에는 차례 잠금만 둔다."""

from contextlib import nullcontext

import pytest
from fakes import files, spelling

from ptah import cli


def args(root):
    return [str(p) for p in files(root)]


@pytest.fixture
def no_model(monkeypatch):
    """모델을 켜지 않는다. 다듬기는 글을 그대로 돌려주는 흉내다."""
    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", spelling)
    monkeypatch.setattr(cli, "ask_judge", lambda: lambda *_: "맞음")
    monkeypatch.setattr(cli, "unload", lambda _: None)


def test_commands_from_empty_to_a_new_mac(store, box, capsys, monkeypatch, tmp_path):
    root = box()
    assert cli.main(["up"]) == 0
    assert "✓ 곡 0, 확인할 곡 0, 다듬을 가사 0" in capsys.readouterr().out
    assert cli.main(["add", *args(root)]) == 0
    assert store.one("status")["songs"] == 0
    assert cli.main(["add", *args(root), "--write"]) == 0
    assert "새로 넣음 1" in capsys.readouterr().out
    monkeypatch.setenv("PTAH_STATE", str(tmp_path / "새 맥"))  # 이 맥에 둔 것이 없다
    assert cli.main(["up"]) == 0
    out = capsys.readouterr().out
    assert "✓ 곡 1, 확인할 곡 1, 다듬을 가사 1" in out
    assert "✓ 파일 2개" in out


def test_lyrics_saves_what_was_done_before_the_model_died(
    stamped, box, capsys, monkeypatch
):
    from ptah.gemma import ModelOff

    box(words="첫 줄이야 정말")
    root = box(
        "노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2", words="둘째야 정말"
    )
    cli.main(["add", *args(root), "--write"])

    def dies(prompt, text):
        if "둘째" in text:
            raise ModelOff("꺼짐")
        return text

    monkeypatch.setattr(cli, "serving", nullcontext)
    monkeypatch.setattr(cli, "ask_gemma", lambda: dies)
    assert cli.main(["lyrics"]) == 1
    assert "이어서" in capsys.readouterr().out
    assert stamped.one("status")["unpolished"] == 1  # 앞 곡은 저장했다
    monkeypatch.setattr(cli, "ask_gemma", lambda: lambda p, t: t)
    assert cli.main(["lyrics"]) == 0
    assert stamped.one("status")["unpolished"] == 0


def test_run_waits_for_the_stamp(store, box, capsys, monkeypatch, no_model):
    root = box()
    cli.main(["add", *args(root), "--write"])
    [(track_id, line)] = cli.unverified(store)
    assert cli.main(["run", *args(root)]) == 1
    out = capsys.readouterr().out
    assert "그대로 1" in out and "기다리는 곡 1" in out and "만듦 0" in out
    assert cli.main(["unverified"]) == 0
    shown = capsys.readouterr().out
    assert shown.startswith("말랑/Tokki//")  # 곡 번호는 보이지 않는다(ADR-0014)
    assert str(track_id) not in shown.split("//")[0]
    assert cli.main(["verify", line, "없는 곡/없는 가수"]) == 1
    assert "없는 곡/없는 가수" in capsys.readouterr().out
    assert cli.main(["verify", "Tokki - 말랑"]) == 0
    assert cli.main(["run"]) == 0
    assert "만듦 1" in capsys.readouterr().out


def test_run_goes_from_picked_files_to_finished_mp3(stamped, box, capsys, no_model):
    from ptah import export

    root = box()
    assert cli.main(["run", *args(root)]) == 0
    assert "만듦 1" in capsys.readouterr().out
    assert [i.name for i in export.finished(stamped)] == ["Tokki-말랑.mp3"]
    with (root / "list.txt").open("a", encoding="utf-8") as f:
        f.write("없는 곡/가수//앨범///3:00\n")
    assert cli.main(["run", *args(root)]) == 1  # 안 맞는 곡이 있으면 하나도 넣지 않는다
    out = capsys.readouterr().out
    assert "1곡이 안 맞아요. 아직 넣지 않았어요" in out
    assert "만듦 0, 고침 0, 그대로 1, 실패 0" in out  # 넣은 곡의 다음 단계는 간다
    assert stamped.one("status")["songs"] == 1


def test_limit_makes_only_a_few_songs(stamped, box, capsys, no_model):
    roots = [
        box(f"노래/{n}//앨범///3:00", f"{n}-노래", 180, f"노래({n})", "앨범")
        for n in "가나다"
    ]
    cli.main(["add", *args(roots[-1]), "--write"])
    cli.main(["lyrics", "--limit", "2"])
    cli.main(["mp3"])
    assert "만듦 2" in capsys.readouterr().out
    cli.main(["lyrics"])
    cli.main(["mp3"])
    assert "만듦 1, 고침 0, 그대로 2" in capsys.readouterr().out


def test_changing_commands_wait_for_the_turn(store, box, capsys):
    from ptah.turn import one_at_a_time

    root = box()
    with one_at_a_time("화면의 run"):
        assert cli.main(["add", *args(root), "--write"]) == 1
        assert "화면의 run이 아직 돌고 있어요" in capsys.readouterr().out
        assert cli.main(["add", *args(root)]) == 0  # 보기만 하는 것은 된다
    assert store.one("status")["songs"] == 0
