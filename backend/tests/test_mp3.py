"""mp3 쓰기와 검사 시험. 칸마다 결함을 하나씩 심는다."""

from dataclasses import replace

import pytest
from fakes import JPEG, PNG, mp3
from mutagen.id3 import APIC, COMM, ID3, POPM, TIT2, TPE1, TPE2, USLT

from ptah import mp3 as m

WORDS = "첫 줄\n\n둘째 줄"
TAGS = m.Tags("가끔/A", "AC/DC", "가끔 - Single", WORDS, JPEG, "image/jpeg")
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
        (lambda t: t.setall("TIT2", [TIT2(encoding=1, text=["가끔 "])]), "제목 값"),
        (
            lambda t: t.setall("TPE1", [TPE1(encoding=1, text=["AC DC"])]),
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
    assert m.file_name("AC/DC", 'What?  "A"') == "AC DC-What A.mp3"
    low = tmp_path / "low.mp3"
    low.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 200)
    assert m.notes(low) == ["128kbps입니다"]
