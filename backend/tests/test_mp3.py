"""mp3 쓰기와 검사 시험. 칸마다 결함을 하나씩 심는다."""

from dataclasses import replace
from pathlib import Path

import pytest
from fakes import JPEG, PNG, mp3
from mutagen.id3 import APIC, COMM, ID3, POPM, TIT2, TPE1, TPE2, USLT

from ptah import mp3 as m

WORDS = "첫 줄\n\n둘째 줄"
TAGS = m.Tags("말랑/A", "AB/CD", "말랑 - Single", WORDS, JPEG, "image/jpeg")
V1 = b"TAG" + b"old".ljust(125, b"\0")


@pytest.fixture
def raw(tmp_path):
    """옛 태그가 덕지덕지 붙은 원본."""
    path = tmp_path / "raw.mp3"
    path.write_bytes(mp3(5) + V1)
    old = ID3()
    old.add(TPE2(encoding=3, text=["앨범 음악가"]))
    old.add(COMM(encoding=3, lang="eng", desc="", text=["메모"]))
    old.save(path, v1=0)
    return path


@pytest.fixture
def done(raw, tmp_path):
    target = tmp_path / "완성.mp3"
    m.make(raw, target, TAGS)
    return target


def test_made_file_is_right_and_source_is_untouched(raw, tmp_path):
    before = raw.read_bytes()
    target = tmp_path / "완성.mp3"
    m.make(raw, target, TAGS)
    assert m.check(target, TAGS) == [] == m.notes(target)
    assert raw.read_bytes() == before
    assert target.read_bytes().endswith(mp3(5))  # 소리 뒤에 남은 것이 없다
    assert sorted(p.name for p in tmp_path.iterdir()) == ["raw.mp3", "완성.mp3"]


def test_png_and_instrumental(raw, tmp_path):
    tags = replace(TAGS, lyrics="", art=PNG, mime="image/png")
    m.make(raw, tmp_path / "b.mp3", tags)
    assert m.check(tmp_path / "b.mp3", tags) == []


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (lambda t: t.setall("TIT2", [TIT2(encoding=1, text=["말랑 "])]), "제목 값"),
        (
            lambda t: t.setall("TPE1", [TPE1(encoding=1, text=["AB CD"])]),
            "아티스트 값",
        ),
        (lambda t: t.delall("TALB"), "앨범 값"),
        (lambda t: t.delall("TSOT"), "제목 정렬"),
        (lambda t: t.delall("TSOP"), "아티스트 정렬"),
        (lambda t: t.delall("TSOA"), "앨범 정렬"),
        (lambda t: t.delall("USLT"), "가사"),
        (lambda t: t.add(USLT(encoding=1, lang="eng", text="또 있음")), "가사"),
        (lambda t: t.delall("APIC"), "앨범아트"),
        (lambda t: t.add(APIC(mime="image/png", type=4, desc="뒤", data=PNG)), "아트"),
        (lambda t: t.setall("POPM", [POPM(email=m.RATED_BY, rating=196)]), "별점"),
        (lambda t: t.setall("POPM", [POPM(email="iTunes", rating=255)]), "별점"),
        (lambda t: t.add(TPE2(encoding=1, text=["앨범 음악가"])), "TPE2"),
    ],
)
def test_every_wrong_field_is_found(done, change, says):
    tags = ID3(done, translate=False)
    change(tags)
    tags.save(done, v1=0, v2_version=3)
    found = m.check(done, TAGS)
    assert len(found) == 1 and says in found[0]


def test_wrong_kind_of_tag_is_found(done, tmp_path):
    ID3(done).save(done, v1=0, v2_version=4)
    assert any("v2.3" in w for w in m.check(done, TAGS))
    done.write_bytes(done.read_bytes() + V1)
    assert any("ID3v1" in w for w in m.check(done, TAGS))
    (tmp_path / "x.mp3").write_bytes(mp3(5))
    assert "읽을 수 없습니다" in m.check(tmp_path / "x.mp3", TAGS)[0]


def test_sound_ignores_tags_but_not_one_byte(raw, done):
    assert m.sound(raw) == m.sound(done)
    assert m.sound_size(raw) == m.sound_size(done) == len(mp3(5))
    data = bytearray(done.read_bytes())
    data[-500] ^= 1
    done.write_bytes(data)
    assert m.sound(raw) != m.sound(done)


def test_ape_tag_is_not_sound(tmp_path):
    from mutagen.apev2 import APEv2

    path = tmp_path / "ape.mp3"
    path.write_bytes(mp3(5))
    tag = APEv2()
    tag["Title"] = "옛 제목"
    tag.save(path)
    assert m.sound_size(path) == len(mp3(5))
    path.write_bytes(path.read_bytes() + V1)
    assert m.sound_size(path) == len(mp3(5))
    m.make(path, tmp_path / "완성.mp3", TAGS)
    assert (tmp_path / "완성.mp3").read_bytes().endswith(mp3(5))


def test_failed_file_never_replaces_the_good_one(raw, done, monkeypatch):
    good = done.read_bytes()
    real = m._write

    def spoil(path, tags):
        real(path, tags)
        path.write_bytes(path.read_bytes()[:-1])

    monkeypatch.setattr(m, "_write", spoil)
    with pytest.raises(m.BadMp3, match="소리"):
        m.make(raw, done, replace(TAGS, title="새 제목"))
    monkeypatch.setattr(m, "_write", lambda *_: None)
    with pytest.raises(m.BadMp3):
        m.make(raw, done, replace(TAGS, title="새 제목"))
    assert done.read_bytes() == good
    assert not list(done.parent.glob(".*.part"))


def test_names_and_bitrate(tmp_path):
    assert m.file_name("AB/CD", 'What?  "A"') == "AB CD-What A.mp3"
    low = tmp_path / "low.mp3"
    low.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 200)
    assert m.notes(low) == ["128kbps예요"]


# ── 인코더 이름표(ADR-0014): 지어낸 소리로 진짜 인코더를 돌린다
def _encoded(tmp_path: Path, name: str, how: str) -> Path:
    """사인파 1초. how: lame(LAME 이름표), lavc(FFmpeg), noxing(머리말 없음)."""
    import shutil
    import subprocess

    if not (shutil.which("ffmpeg") and shutil.which("lame")):
        pytest.fail("ffmpeg와 lame이 필요하다(CI는 python.yml이 설치한다)")
    wav = tmp_path / f"{name}.wav"
    out = tmp_path / f"{name}.mp3"
    sine = "sine=frequency=440:duration=1:sample_rate=44100"
    run = lambda *a: subprocess.run(a, check=True, capture_output=True)  # noqa: E731
    if how == "lame":
        run("ffmpeg", "-y", "-f", "lavfi", "-i", sine, "-ac", "2", str(wav))
        run("lame", "--silent", "-b", "320", str(wav), str(out))
    else:
        extra = ["-write_xing", "0"] if how == "noxing" else []
        run(
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            sine,
            "-ac",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            *extra,
            str(out),
        )
    return out


def _decoded(path: Path) -> bytes:
    import subprocess

    return subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "s16le", "-"],
        check=True,
        capture_output=True,
    ).stdout


def _renamed(path: Path, name: bytes) -> Path:
    """이름표를 다른 이름으로 바꾸고 CRC를 맞춘 파일(다른 인코더 흉내)."""
    start, _end = m._sound_range(path)
    data = bytearray(path.read_bytes())
    found = m._info(bytes(data[start : start + 2048]))
    assert not isinstance(found, str)
    at, crc_at = found
    data[start + at : start + at + 9] = name
    crc = m.crc16(bytes(data[start : start + crc_at]))
    data[start + crc_at : start + crc_at + 2] = crc.to_bytes(2, "big")
    out = path.with_name(f"other-{path.name}")
    out.write_bytes(bytes(data))
    return out


@pytest.mark.parametrize("how", ["lame", "lavc", "other", "noxing"])
def test_encoder_label_is_unified_and_sound_is_unchanged(
    tmp_path: Path, how: str
) -> None:
    source = _encoded(tmp_path, how, "lavc" if how == "other" else how)
    if how == "other":
        source = _renamed(source, b"GOGO3.13\x00")
    before = m.label(source)
    target = tmp_path / "out.mp3"
    m.make(source, target, TAGS)
    assert m.check(target, TAGS) == []
    assert _decoded(target) == _decoded(source)  # 푼 소리가 샘플까지 같다
    assert m.sound(target) == m.sound(source)  # 지문도 같다
    a = source.read_bytes()[m._sound_range(source)[0] :]
    b = target.read_bytes()[m._sound_range(target)[0] :]
    changed = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
    if how in ("lame", "lavc"):
        assert before == "바꿀 것" and m.label(target) == "통일됨"
        assert len(changed) <= 11 and all(i < 2048 for i in changed)  # 이름표와 CRC만
        assert b.count(m.LABEL) == 1
    else:
        assert (
            before
            == m.label(target)
            == ("다른 이름표" if how == "other" else "머리말 없음")
        )
        assert changed == []  # 손대지 않는다


def test_blank_label_would_lose_gapless_info(tmp_path: Path) -> None:
    """이름표를 비우면 디코더가 앞뒤 무음 정보를 버려 길어진다. 그래서 `LAME`으로."""
    source = _encoded(tmp_path, "gap", "lavc")
    blank = _renamed(source, bytes(9))
    assert len(_decoded(blank)) > len(_decoded(source))
    target = tmp_path / "out.mp3"
    m.make(source, target, TAGS)
    assert len(_decoded(target)) == len(_decoded(source)) == 44100 * 2 * 2


def test_label_only_difference_is_the_same_sound(tmp_path: Path) -> None:
    source = _encoded(tmp_path, "s", "lavc")
    other = _renamed(source, b"LAME3.100")
    assert m.sound(other) == m.sound(source)
    assert m.sound(other, label_zeroed=False) != m.sound(source, label_zeroed=False)


def test_bad_crc_header_is_left_alone(tmp_path: Path) -> None:
    source = _encoded(tmp_path, "c", "lavc")
    start, _ = m._sound_range(source)
    data = bytearray(source.read_bytes())
    found = m._info(bytes(data[start : start + 2048]))
    assert not isinstance(found, str)
    _at, crc_at = found
    data[start + crc_at] ^= 0xFF  # 뜻을 모르는 구조
    source.write_bytes(bytes(data))
    assert m.label(source) == "구조가 다름"
    target = tmp_path / "out.mp3"
    m.make(source, target, TAGS)
    assert target.read_bytes()[m._sound_range(target)[0] :] == bytes(data[start:])


def test_encoder_tags_are_not_carried(tmp_path: Path) -> None:
    """넣은 mp3에 인코더 칸(TSSE, TENC)과 ID3v1, APE가 있어도 완성본에는 없다."""
    from mutagen.apev2 import APEv2
    from mutagen.id3 import ID3, TENC, TSSE

    source = _encoded(tmp_path, "t", "lavc")
    ape = APEv2()
    ape["Encoder"] = "LAME"
    ape.save(source)  # APE 뒤에 ID3v1(흔한 순서)
    id3 = ID3(source)
    id3.add(TSSE(encoding=3, text=["Lavf61.1.100"]))
    id3.add(TENC(encoding=3, text=["누군가"]))
    id3.save(source, v1=2)
    assert (
        source.read_bytes()[-128:-125] == b"TAG" and b"APETAGEX" in source.read_bytes()
    )
    target = tmp_path / "out.mp3"
    m.make(source, target, TAGS)
    assert m.check(target, TAGS) == []
    frames = {k[:4] for k in ID3(target)}
    assert not frames & {"TSSE", "TENC"}
    tail = target.read_bytes()[-200:]
    assert b"TAG" not in tail[-128:-125] and b"APETAGEX" not in target.read_bytes()


def test_quality_notes(tmp_path: Path) -> None:
    import subprocess

    low = _encoded(tmp_path, "q", "lavc")
    assert m.quality(low) == "192kbps예요"
    vbr = tmp_path / "vbr.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:a",
            "libmp3lame",
            "-q:a",
            "4",
            str(vbr),
        ],
        check=True,
        capture_output=True,
    )
    note = m.quality(vbr)
    assert (
        note is not None and note.startswith("평균 ") and note.endswith("kbps예요(VBR)")
    )
    high = _encoded(tmp_path, "h", "lame")
    assert m.quality(high) is None
