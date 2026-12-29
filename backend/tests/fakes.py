"""가짜 mp3와 그림, 모델 흉내."""

from pathlib import Path

from ptah.ingest import Basket, Planned
from ptah.polish import Ask

JPEG = b"\xff\xd8\xff\xe0art-"
PNG = b"\x89PNG\r\n\x1a\nart-"
FRAME = (
    b"\xff\xfb\xe4\x00" + b"\x00" * 956
)  # MPEG1 Layer3 320k 48kHz 한 프레임(960바이트). 48kHz라 다시 인코딩하지 않는다


def mp3(seconds: float, take: int = 0) -> bytes:
    """가짜 mp3. `take`가 다르면 소리 데이터가 다르다(다른 녹음)."""
    frame = FRAME[:4] + bytes([take % 256]) * (len(FRAME) - 4)
    return frame * int(seconds * 48_000 / 1152)  # 한 프레임은 1,152샘플(0.024초)


def spelling(*pairs: tuple[str, str]) -> Ask:
    """줄은 그대로 두고 정한 말만 바꾸는 모델."""

    def ask(prompt: str, text: str) -> str:
        for before, after in pairs:
            text = text.replace(before, after)
        return text

    return ask


def answers(*replies: str) -> Ask:
    """부를 때마다 정한 답을 차례로 내는 모델."""
    left = iter(replies)
    return lambda prompt, text: next(left)


def files(folder: Path) -> list[Path]:
    """폴더 안의 파일 전부. 사용자가 한꺼번에 고른 것처럼 넘긴다."""
    return sorted(p for p in folder.iterdir() if p.is_file())


def picked(*folders: Path) -> Basket:
    """폴더들의 파일을 한꺼번에 고른 바구니."""
    basket = Basket()
    for folder in folders:
        basket.add_paths(files(folder))
    return basket


def songs(*folders: Path) -> list[Planned]:
    """고른 파일로 짝지은 곡. 안 맞는 곡이 있으면 시험이 멈춘다."""
    plan = picked(*folders).plan()
    assert plan.ready, [s.problems for s in plan.bad()]
    return plan.songs
