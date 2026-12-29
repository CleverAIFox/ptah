"""샘플링 레이트를 48,000Hz로 맞춘다(ADR-0014 「샘플링 레이트 통일」).

완성본을 모두 48kHz로 맞추려고, 48kHz가 아닌 mp3만 한 번 다시 인코딩한다. 이미
48kHz인 mp3는 손대지 않는다(소리 1바이트도 바꾸지 않는다). 비트 전송률만 다른 곡은
바꾸지 않는다.

- 풀기: libsndfile(mpg123)로 부동소수점(float64)으로 푼다.
- 리샘플: soxr의 VHQ(정밀도 28비트). 음량은 바꾸지 않는다.
- 쓰기: libsndfile(LAME)로 48kHz, 320kbps CBR, 스테레오.
  모노는 두 채널에 같게 넣는다.
- LAME가 첫 프레임에 쓰는 Info 머리말(인코더 이름이 든 빈 프레임)은 떼어 낸다.
  FFmpeg의 `-write_xing 0`과 같은 모양이다. 앞뒤 무음 정보가 없어져
  길이가 약 0.03초 는다. 태그는 쓰지 않는다.
- 같은 입력이면 같은 파일이 나온다. 도구의 판은 `CONVERTER`에 적어 둔다. 판이 바뀌면
  작업 폴더의 옛 결과를 쓰지 않고 원본에서 다시 만든다.

변환 뒤 확인(하나라도 틀리면 쓰지 않는다): 48,000Hz, 스테레오, 320kbps CBR, Info
머리말과 태그 없음, 길이 차이 0.05초 미만, 끝까지 풀림, 되돌려 견준 소리(SNR)가
`MIN_SNR_DB` 이상, 음량 차이 `MAX_LEVEL_DB` 미만.
기준값은 시험(tests/test_resample.py)으로 정했다.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, cast

from mutagen.mp3 import MP3, BitrateMode

from . import mp3

HZ = 48_000
KBPS = 320
MAX_LENGTH_DIFF = 0.05  # 초
MIN_SNR_DB = 12.0  # 되돌려 견준 소리의 신호 대 잡음비. 시험으로 정한 값
MAX_LEVEL_DB = 0.5  # 음량 차이(RMS). 음량은 바꾸지 않는다
_LAG = 8192  # 앞뒤 무음(인코더 지연)을 맞춰 볼 범위(샘플)
NOTE = "48kHz로 맞춰요"


class NotConverted(mp3.BadMp3):
    """변환하지 못했거나 확인을 통과하지 못했다. 원본은 그대로다."""


def _versions() -> str:
    import soundfile
    import soxr

    return (
        f"soundfile {soundfile.__version__}, libsndfile "
        f"{soundfile.__libsndfile_version__}, soxr {soxr.__version__} VHQ, "
        f"{HZ}Hz {KBPS}k CBR"
    )


CONVERTER = _versions()
CONVERTER_ID = hashlib.sha256(CONVERTER.encode()).hexdigest()[:12]


def sample_rate(path: Path) -> int:
    """mp3의 샘플링 레이트(Hz)."""
    return int(cast("Any", MP3(path)).info.sample_rate)


def needs(path: Path) -> bool:
    """48kHz가 아니어서 맞춰야 하는가."""
    return sample_rate(path) != HZ


def _read(path: Path) -> tuple[Any, int]:
    import numpy as np
    import soundfile

    data, rate = soundfile.read(str(path), dtype="float64", always_2d=True)
    return np.ascontiguousarray(data), int(rate)


def _strip_info(path: Path) -> None:
    """첫 프레임이 Info/Xing 머리말이면 그 프레임만 떼어 낸다(소리 프레임은 그대로)."""
    data = path.read_bytes()
    if length := mp3.info_frame_length(data[: mp3._FIRST]):
        path.write_bytes(data[length:])


def _encode(source: Path, target: Path) -> None:
    import numpy as np
    import soundfile
    import soxr

    data, rate = _read(source)
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    elif data.shape[1] != 2:
        raise NotConverted("채널이 둘보다 많아요")
    out = soxr.resample(data, rate, HZ, quality="VHQ")
    soundfile.write(
        str(target),
        out,
        HZ,
        format="MP3",
        subtype="MPEG_LAYER_III",
        bitrate_mode="CONSTANT",
        compression_level=0.0,  # CBR에서 0은 가장 높은 비트 전송률(320kbps)
    )
    _strip_info(target)
    mp3.strip_tags(target)


def snr(source: Path, made: Path) -> tuple[float, float]:
    """변환한 것을 원래 레이트로 되돌려 원본과 견준 (신호 대 잡음비, 음량 차이) dB."""
    import numpy as np
    import soxr

    a, rate = _read(source)
    b, b_rate = _read(made)
    if a.shape[1] == 1:
        a = np.repeat(a, 2, axis=1)
    back = soxr.resample(b, b_rate, rate, quality="VHQ")
    x, y = a.mean(axis=1), back.mean(axis=1)
    window = min(len(x), len(y), rate * 20)
    n = 1 << (2 * window - 1).bit_length()
    corr = np.fft.irfft(
        np.fft.rfft(y[:window], n) * np.conj(np.fft.rfft(x[:window], n)), n
    )
    lags = np.concatenate([corr[: _LAG + 1], corr[-_LAG:]])
    best = int(np.argmax(lags))
    lag = best if best <= _LAG else best - (2 * _LAG + 1)
    if lag >= 0:
        aa, bb = a, back[lag:]
    else:
        aa, bb = a[-lag:], back
    m = min(len(aa), len(bb))
    signal = float(np.sum(aa[:m] ** 2))
    noise = float(np.sum((aa[:m] - bb[:m]) ** 2))
    other = float(np.sum(bb[:m] ** 2))
    if signal == 0 or other == 0:
        return (float("inf"), 0.0) if signal == other else (float("-inf"), 99.0)
    level = abs(10 * float(np.log10(other / signal)))
    if noise == 0:
        return float("inf"), level
    return 10 * float(np.log10(signal / noise)), level


def problems(source: Path, made: Path) -> list[str]:
    """변환한 파일의 확인. 비어 있으면 맞다."""
    import soundfile

    wrong: list[str] = []
    info = cast("Any", MP3(made)).info
    if info.sample_rate != HZ:
        wrong.append(f"샘플링 레이트가 {info.sample_rate}Hz예요")
    if info.channels != 2:
        wrong.append("스테레오가 아니에요")
    if info.bitrate_mode == BitrateMode.VBR or round(info.bitrate / 1000) != KBPS:
        wrong.append("320kbps CBR이 아니에요")
    if mp3.label(made) != "머리말 없음":
        wrong.append("Info 머리말이 남아 있어요")
    start, end = mp3._sound_range(made)
    if start != 0 or end != made.stat().st_size:
        wrong.append("태그가 남아 있어요")
    before = cast("Any", MP3(source)).info.length
    if abs(info.length - before) >= MAX_LENGTH_DIFF:
        wrong.append(f"길이가 {abs(info.length - before):.3f}초 달라요")
    try:
        frames = soundfile.info(str(made)).frames
        decoded, _ = _read(made)
        if len(decoded) != frames or frames < (before - MAX_LENGTH_DIFF) * HZ:
            wrong.append("끝까지 풀리지 않아요")
    except Exception as e:  # noqa: BLE001 - 풀지 못하면 그 까닭을 적는다
        wrong.append(f"끝까지 풀리지 않아요({e})")
        return wrong
    value, level = snr(source, made)
    if value < MIN_SNR_DB:
        wrong.append(f"되돌려 견준 소리가 원본과 달라요({value:.1f}dB)")
    if level >= MAX_LEVEL_DB:
        wrong.append(f"음량이 {level:.2f}dB 달라졌어요")
    return wrong


def convert(source: Path, target: Path) -> None:
    """`source`를 48kHz로 맞춰 `target`에 쓴다. 확인을 통과해야 이름을 준다.

    Raises:
        NotConverted: 변환하지 못했거나 확인을 통과하지 못했다.
    """
    part = target.with_name(f".{target.name}.part")
    try:
        _encode(source, part)
        if wrong := problems(source, part):
            raise NotConverted(", ".join(wrong))
        with part.open("rb+") as f:
            os.fsync(f.fileno())
        part.replace(target)
    except NotConverted:
        raise
    except Exception as e:  # noqa: BLE001 - 읽거나 쓰지 못한 까닭을 그대로 보인다
        raise NotConverted(f"48kHz로 맞추지 못했어요({e})") from e
    finally:
        part.unlink(missing_ok=True)


def prepared(source: Path, folder: Path) -> Path:
    """완성본을 만들 소리 파일. 48kHz면 원본 그대로, 아니면 작업 폴더에 맞춘 것.

    작업 폴더의 결과는 원본의 sha256과 도구 판으로 이름 짓는다. 판이 바뀌면 이름이
    달라져 원본에서 다시 만든다. 원본은 읽기만 한다.
    """
    if not needs(source):
        return source
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    target = folder / f"48k-{digest}-{CONVERTER_ID}.mp3"
    if not target.exists():
        for old in folder.glob(f"48k-{digest}-*.mp3"):  # 옛 판의 결과
            old.unlink(missing_ok=True)
        convert(source, target)
    return target
