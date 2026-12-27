"""가짜 mp3와 그림, 모델 흉내."""

from ptah.polish import Ask

JPEG = b"\xff\xd8\xff\xe0art-"
PNG = b"\x89PNG\r\n\x1a\nart-"
FRAME = (
    b"\xff\xfb\xe0\x00" + b"\x00" * 1040
)  # MPEG1 Layer3 320k 44.1kHz 한 프레임(1044바이트)


def mp3(seconds: float) -> bytes:
    return FRAME * round(seconds * 40_000 / len(FRAME))  # 320k는 1초에 4만 바이트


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
