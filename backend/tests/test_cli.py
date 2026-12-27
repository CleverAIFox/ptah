"""명령줄 입구 시험."""

import pytest

from ptah.cli import main


def test_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    """명령 없이 부르면 도움말을 보이고 0으로 끝난다."""
    assert main([]) == 0
    assert "usage: ptah" in capsys.readouterr().out
