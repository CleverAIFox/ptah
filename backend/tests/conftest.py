"""가짜 받은함. 실제 음원과 가사는 넣지 않는다."""

from pathlib import Path

import pytest
from fakes import JPEG, mp3


@pytest.fixture
def box(tmp_path: Path):
    for d in ("노래", "가사", "앨범아트"):
        (tmp_path / d).mkdir()
    (tmp_path / "노래.txt").write_text("", encoding="utf-8")

    def add(
        line="가끔/Crush//가끔 - Single///4:23",
        mp3_name="Crush-가끔",
        sec=263,
        text="가끔",
        art="가끔 - Single",
        words="첫 줄\n둘째 줄",
        image=JPEG,
    ):
        with (tmp_path / "노래.txt").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        if mp3_name:
            (tmp_path / "노래" / f"{mp3_name}.mp3").write_bytes(mp3(sec))
        if text:
            (tmp_path / "가사" / f"{text}.txt").write_text(words, encoding="utf-8")
        if art:
            (tmp_path / "앨범아트" / f"{art}.jfif").write_bytes(image)
        return tmp_path

    return add
