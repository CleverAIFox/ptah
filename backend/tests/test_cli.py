"""명령줄 입구 시험."""

import pytest

from ptah.cli import main


def test_command_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    """명령 없이 부르면 쓰는 법을 보이고 멈춘다."""
    with pytest.raises(SystemExit) as stop:
        main([])
    assert stop.value.code == 2
    assert "usage: ptah" in capsys.readouterr().err


def test_folders_need_both(capsys: pytest.CaptureFixture[str]) -> None:
    """폴더는 둘을 함께 바꾼다."""
    with pytest.raises(SystemExit):
        main(["folders", "하나"])
    assert "함께" in capsys.readouterr().err


def test_lines_show_up_through_a_pipe() -> None:
    """파이프로 받아도 끝나기 전에 한 줄씩 보인다(사용자 지시)."""
    import subprocess
    import sys
    from selectors import EVENT_READ, DefaultSelector

    child = (
        "import sys, time\n"
        "from ptah import cli\n"
        "def folders(paths, say=print):\n"
        "    say('하나')\n"
        "    time.sleep(30)\n"
        "    return 0\n"
        "cli._folders = folders\n"
        "sys.exit(cli.main(['folders']))\n"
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
