"""가짜 mp3와 그림. 실제 음원과 그림은 넣지 않는다."""

JPEG = b"\xff\xd8\xff\xe0art-"
PNG = b"\x89PNG\r\n\x1a\nart-"
FRAME = (
    b"\xff\xfb\xe0\x00" + b"\x00" * 1040
)  # MPEG1 Layer3 320k 44.1kHz 한 프레임(1044바이트)


def mp3(seconds: float) -> bytes:
    return FRAME * round(seconds * 40_000 / len(FRAME))  # 320k는 1초에 4만 바이트
