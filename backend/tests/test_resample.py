"""48kHz 통일(ADR-0014): 48kHz가 아닌 mp3만 한 번 변환하고, 확인을 통과해야 쓴다.

소리는 지어낸 것이다(화음과 약한 잡음). soundfile(libsndfile의 LAME)로 원본을 만든다.
기준값(SNR 12dB, 음량 0.5dB, 길이 0.05초)은 여기서 정한다: 제대로 변환한 것은 넘고,
음량을 바꾸거나 다른 소리이거나 길이가 다르면 걸린다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
import soundfile
from mutagen.id3 import ID3, TIT2, TSSE
from mutagen.mp3 import MP3, BitrateMode

from ptah import mp3, resample


def song(seconds: float = 31, hz: int = 44100, seed: int = 1) -> Any:
    """곡 흉내: 화음 다섯과 약한 잡음, 천천히 바뀌는 음량. 스테레오."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * hz)) / hz
    notes = [(220, 0.0), (277, 1.0), (330, 2.0), (440, 0.5), (1760, 0.2)]
    x = sum(0.1 * np.sin(2 * np.pi * (f + seed) * t + p) for f, p in notes)
    x = x * (0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * t)) + 0.01 * rng.standard_normal(
        len(t)
    )
    return np.stack([x, np.roll(x, 37)], 1) * 0.8


def written(path: Path, data: Any, hz: int, kbps: int = 320) -> Path:
    """LAME로 쓴다. 첫 프레임에 LAME의 Info 머리말이 붙고, 인코더 태그를 단다."""
    level = {320: 0.0, 192: (320 - 192) / (320 - 32)}[kbps]
    soundfile.write(
        str(path),
        data,
        hz,
        format="MP3",
        subtype="MPEG_LAYER_III",
        bitrate_mode="CONSTANT",
        compression_level=level,
    )
    tags = ID3()
    tags.add(TIT2(encoding=1, text=["원래 제목"]))
    tags.add(TSSE(encoding=1, text=["LAME"]))
    tags.save(path, v2_version=3)
    return path


def info(path: Path) -> Any:
    return cast("Any", MP3(path)).info


def test_44k_becomes_48k_stereo_320_cbr_without_header_or_tags(tmp_path: Path) -> None:
    source = written(tmp_path / "a.mp3", song(), 44100)
    assert mp3.label(source) == "바꿀 것"  # LAME 머리말이 있는 원본
    before = source.read_bytes()
    out = tmp_path / "b.mp3"

    resample.convert(source, out)

    i = info(out)
    assert (i.sample_rate, i.channels, round(i.bitrate / 1000)) == (48000, 2, 320)
    assert i.bitrate_mode != BitrateMode.VBR
    assert mp3.label(out) == "머리말 없음"  # Info 머리말과 그 안의 인코더 이름이 없다
    assert mp3._sound_range(out) == (0, out.stat().st_size)  # 태그 없음
    assert abs(i.length - info(source).length) < 0.05
    value, level = resample.snr(source, out)
    assert value >= resample.MIN_SNR_DB + 3, value  # 기준과 넉넉히 떨어져 있다
    assert level < resample.MAX_LEVEL_DB / 5, level
    assert resample.problems(source, out) == []
    assert source.read_bytes() == before  # 원본은 읽기만 한다


def test_same_input_gives_the_same_file(tmp_path: Path) -> None:
    source = written(tmp_path / "a.mp3", song(), 44100)
    resample.convert(source, tmp_path / "1.mp3")
    resample.convert(source, tmp_path / "2.mp3")
    assert (tmp_path / "1.mp3").read_bytes() == (tmp_path / "2.mp3").read_bytes()


def test_mono_becomes_stereo(tmp_path: Path) -> None:
    source = written(tmp_path / "a.mp3", song()[:, :1], 44100)
    assert info(source).channels == 1
    resample.convert(source, tmp_path / "b.mp3")
    assert info(tmp_path / "b.mp3").channels == 2


def test_48k_is_never_touched_even_at_another_bitrate(tmp_path: Path) -> None:
    for kbps in (320, 192):
        source = written(tmp_path / f"{kbps}.mp3", song(hz=48000), 48000, kbps)
        before = source.read_bytes()
        assert not resample.needs(source)
        assert resample.prepared(source, tmp_path) == source  # 그대로 쓴다
        assert source.read_bytes() == before
    assert mp3.quality(tmp_path / "192.mp3") == "192kbps예요"  # 알리기만 한다
    assert not list(tmp_path.glob("48k-*"))


def test_checks_catch_volume_other_sound_and_length(tmp_path: Path) -> None:
    source = written(tmp_path / "a.mp3", song(), 44100)
    good = tmp_path / "good.mp3"
    resample.convert(source, good)

    def made(data: Any, name: str) -> Path:
        path = tmp_path / name
        soundfile.write(
            str(path),
            data,
            48000,
            format="MP3",
            subtype="MPEG_LAYER_III",
            bitrate_mode="CONSTANT",
            compression_level=0.0,
        )
        resample._strip_info(path)
        return path

    decoded, _ = soundfile.read(str(good), dtype="float64", always_2d=True)
    quiet = made(decoded * 0.8, "quiet.mp3")  # 음량 -1.9dB
    other = made(song(hz=48000, seed=7), "other.mp3")  # 다른 소리, 같은 길이
    short = made(decoded[:-48000], "short.mp3")  # 1초 짧다
    assert any("음량" in w for w in resample.problems(source, quiet))
    assert any("소리가 원본과 달라요" in w for w in resample.problems(source, other))
    assert any("길이가" in w for w in resample.problems(source, short))
    assert resample.snr(source, other)[0] < resample.MIN_SNR_DB - 6


def test_a_bad_result_is_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = written(tmp_path / "a.mp3", song(), 44100)
    monkeypatch.setattr(
        resample, "problems", lambda _s, _m: ["되돌려 견준 소리가 원본과 달라요(3.0dB)"]
    )
    with pytest.raises(resample.NotConverted, match="달라요"):
        resample.convert(source, tmp_path / "b.mp3")
    assert not (tmp_path / "b.mp3").exists() and not list(tmp_path.glob(".*part"))


def test_new_tool_version_remakes_from_the_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = written(tmp_path / "a.mp3", song(), 44100)
    folder = tmp_path / "work"
    folder.mkdir()
    first = resample.prepared(source, folder)
    assert first != source and resample.sample_rate(first) == 48000
    assert resample.prepared(source, folder) == first  # 같은 판이면 다시 쓴다
    monkeypatch.setattr(resample, "CONVERTER_ID", "newversion00")
    second = resample.prepared(source, folder)
    assert second != first and second.exists() and not first.exists()
