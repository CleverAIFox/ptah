"""`ptah unverified`와 `ptah verify`가 오라클 보관함에서 돈다.

ptah-verify 스킬이 이 두 명령을 쓴다.
"""

from __future__ import annotations

import pytest

from ptah import cli
from ptah.library import Library

from .test_library import (
    add,
    lib,  # noqa: F401 - 픽스처
    mp3,
    song,
)


@pytest.fixture
def on(lib: Library, monkeypatch: pytest.MonkeyPatch) -> Library:  # noqa: F811
    monkeypatch.setattr(cli, "open_library", lambda: lib)
    return lib


def test_unverified_shows_list_lines_without_ids(
    on: Library, capsys: pytest.CaptureFixture[str]
) -> None:
    ids = add(
        on,
        song("가", duration_ms=179_900, mp3=mp3("가", ms=179_900)),
        song("나", artist="을"),
    )
    on.verify([ids[1]])
    assert cli.main(["unverified"]) == 0
    assert capsys.readouterr().out == "가/가수//앨범///2:59////애플\n"  # 초는 버린다


def test_verify_by_line_or_name_stamps_only_waiting_songs(
    on: Library, capsys: pytest.CaptureFixture[str]
) -> None:
    add(on, song("가"), song("나"), song("다"))
    assert cli.main(["verify", "가/가수//앨범///3:00////애플", "가수 - 나"]) == 0
    assert capsys.readouterr().out == "✓ 확인 2, 남은 곡 1\n"
    assert [r["title"] for r in on.songs() if not r["verified"]] == ["다"]


def test_verify_stamps_nothing_when_one_name_is_unknown(
    on: Library, capsys: pytest.CaptureFixture[str]
) -> None:
    add(on, song("가"))
    assert cli.main(["verify", "가수 - 가", "가수 - 없는곡"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("✕ 확인을 기다리는 곡에 없어 아무것도 찍지 않았어요")
    assert all(not r["verified"] for r in on.songs())
