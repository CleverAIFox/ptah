"""시험이 쓰는 가짜 파일. 실제 음원, 가사, 앨범아트는 넣지 않는다.

진짜 오라클, Object Storage, 허깅페이스에는 붙지 않는다.
오라클 시험은 `tests/oracle`에서 공식 무료 컨테이너로 한다.
"""

from pathlib import Path

import pytest
from fakes import JPEG, mp3

from ptah import gemma, jobs, musicbrainz


@pytest.fixture(autouse=True)
def own_state(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
):
    """모든 시험이 저마다의 잠금 파일 자리를 쓴다.

    진짜 보관함과 열쇠, 맥의 모델은 쓰지 않는다.
    """
    state = tmp_path_factory.mktemp("mac")
    monkeypatch.setenv("PTAH_STATE", str(state))
    # 진행 기록과 작업 폴더도 시험마다 따로(맥의 Application Support, Caches를 안 씀)
    monkeypatch.setattr(jobs, "STATE", state)
    monkeypatch.setattr(jobs, "JOBS", state / "jobs")
    monkeypatch.setattr(jobs, "WORK", tmp_path_factory.mktemp("work"))
    # 맥의 Ollama는 다른 일과 함께 쓴다. 시험은 모델을 돌리지 않고 닿지 않는 자리를 본다
    monkeypatch.setattr(gemma, "URL", "http://127.0.0.1:9")
    # 진짜 MusicBrainz에 묻지 않는다. 묻는 시험은 가짜 fetch를 넘긴다
    monkeypatch.setattr(musicbrainz, "fetch", _no_musicbrainz)


def _no_musicbrainz(_name: str) -> dict[str, object]:
    raise ConnectionError("시험은 MusicBrainz에 닿지 않는다")


@pytest.fixture
def box(tmp_path: Path):
    """가짜 파일 한 벌을 만든다.

    폴더 이름은 아무것이나 된다(폴더 이름에 기대지 않는다).
    """
    (tmp_path / "list.txt").write_text("", encoding="utf-8")

    def add(
        line="말랑/Tokki//말랑 - Single///4:23",
        mp3_name="Tokki-말랑",
        sec=263,
        text="말랑",
        art="말랑 - Single",
        words="첫 줄\n둘째 줄",
        image=JPEG,
    ):
        with (tmp_path / "list.txt").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        if mp3_name:
            (tmp_path / f"{mp3_name}.mp3").write_bytes(mp3(sec))
        if text:
            (tmp_path / f"{text}.txt").write_text(words, encoding="utf-8")
        if art:
            (tmp_path / f"{art}.jfif").write_bytes(image)
        return tmp_path

    return add
