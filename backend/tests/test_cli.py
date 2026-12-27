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
