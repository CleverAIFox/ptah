"""명령줄 입구 시험."""

import pytest

from ptah.cli import main


def test_command_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    """명령 없이 부르면 쓰는 법을 보이고 멈춘다."""
    with pytest.raises(SystemExit) as stop:
        main([])
    assert stop.value.code == 2
    assert "usage: ptah" in capsys.readouterr().err


def test_cloudflare_commands_are_gone(capsys: pytest.CaptureFixture[str]) -> None:
    """옛 Cloudflare 길의 명령은 없다. 곡은 앱 화면에서 넣는다(ADR-0013)."""
    for gone in ("up", "add", "lyrics", "mp3", "run", "export", "changes", "label"):
        with pytest.raises(SystemExit):
            main([gone])
        assert "invalid choice" in capsys.readouterr().err


def test_folders_command_is_gone(capsys: pytest.CaptureFixture[str]) -> None:
    """폴더를 정하는 명령은 없다(ADR-0011)."""
    with pytest.raises(SystemExit):
        main(["folders"])
    assert "invalid choice" in capsys.readouterr().err


def test_offline_command_says_so_and_stops(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """인터넷이 없으면 까닭을 한 줄로 보이고 1로 끝난다. 예외를 쏟지 않는다."""
    from ptah import cli
    from ptah.oracle import Offline

    def offline() -> None:
        raise Offline

    monkeypatch.setattr(cli, "open_library", offline)
    assert main(["unverified"]) == 1
    assert capsys.readouterr().out == "✕ 인터넷에 연결되지 않았어요\n"


def test_lines_show_up_through_a_pipe() -> None:
    """파이프로 받아도 끝나기 전에 한 줄씩 보인다(사용자 지시)."""
    import subprocess
    import sys
    from selectors import EVENT_READ, DefaultSelector

    child = (
        "import sys, time\n"
        "from ptah import cli\n"
        "def unverified(say=print):\n"
        "    say('하나')\n"
        "    time.sleep(30)\n"
        "    return 0\n"
        "cli._unverified = unverified\n"
        "sys.exit(cli.main(['unverified']))\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", child], stdout=subprocess.PIPE, text=True
    ) as run:
        try:
            assert run.stdout is not None
            with DefaultSelector() as sel:
                sel.register(run.stdout, EVENT_READ)
                assert sel.select(timeout=10), "끝날 때까지 아무것도 나오지 않았다"
            assert run.stdout.readline() == "하나\n"
        finally:
            run.kill()


def test_turn_is_released_when_the_process_dies() -> None:
    """명령줄이 죽으면 차례가 풀린다(사용자 지시)."""
    import subprocess
    import sys

    from ptah.turn import Busy, take_turn

    child = (
        "import time\n"
        "from ptah.turn import take_turn\n"
        "take_turn('명령줄의 lyrics')\n"
        "print('잡음', flush=True)\n"
        "time.sleep(60)\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", child], stdout=subprocess.PIPE, text=True
    ) as run:
        assert run.stdout is not None
        assert run.stdout.readline() == "잡음\n"
        with pytest.raises(Busy, match="명령줄의 lyrics"):
            take_turn("화면의 lyrics")
        run.kill()
        run.wait()
    take_turn("화면의 lyrics").close()
