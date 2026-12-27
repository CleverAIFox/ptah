"""짝짓기와 가사 규칙 시험."""

import unicodedata
from types import SimpleNamespace

import pytest
from fakes import JPEG, mp3

from ptah import inbox
from ptah import lyrics as rules
from ptah.inbox import Problem, key, parse_line, read_inbox


def reasons(root):
    return [why for _, _, why in read_inbox(root).problems]


# ── 한 줄 읽기


def test_line_defaults_to_apple():
    e = parse_line(1, "가끔/Crush//가끔 - Single///4:23", set())
    assert (e.title, e.artist, e.album, e.duration_ms, e.source) == (
        "가끔",
        "Crush",
        "가끔 - Single",
        263000,
        "애플",
    )


def test_line_with_other_source():
    e = parse_line(1, "고칠게/진원//다섯남자와 아기천사///4:03////벅스", set())
    assert (e.album, e.duration_ms, e.source) == ("다섯남자와 아기천사", 243000, "벅스")


def test_bugs_title_with_parentheses_and_comma():
    line = (
        "꽃보다 남자 (Rock ver.) (유성화원 한국어 버전)/김연우"
        "//꽃보다 남자 (流星花園, 유성화원) (OST 스페셜 리패키지)///4:30////벅스"
    )
    e = parse_line(1, line, set())
    assert e.title == "꽃보다 남자 (Rock ver.) (유성화원 한국어 버전)"
    assert e.album == "꽃보다 남자 (流星花園, 유성화원) (OST 스페셜 리패키지)"


@pytest.mark.parametrize("source", ["애플", "벅스"])
def test_every_source_is_readable(source):
    assert parse_line(1, f"가/나//다///3:00////{source}", set()).source == source


def test_slash_in_artist_is_solved_by_mp3_name():
    e = parse_line(
        1, "Thunderstruck/AC/DC//The Razors Edge///4:52", {key("AC DC-Thunderstruck")}
    )
    assert (e.title, e.artist) == ("Thunderstruck", "AC/DC")
    with pytest.raises(Problem):
        parse_line(1, "Thunderstruck/AC/DC//The Razors Edge///4:52", set())


@pytest.mark.parametrize(
    "line",
    [
        "가끔/Crush//가끔",
        "가끔//앨범///4:23",
        "가끔/Crush/앨범///4:23",
        "가끔/Crush//앨범///4:73",
        "/Crush//앨범///4:23",
        "가끔/Crush//앨범///4:23////유튜브",
    ],
)
def test_broken_line_is_rejected(line):
    with pytest.raises(Problem):
        parse_line(1, line, set())


# ── 짝짓기


def test_title_only_lyrics_work_when_title_is_unique(box):
    r = read_inbox(box())
    assert not r.problems and r.songs[0].lyrics_raw == "첫 줄\n둘째 줄"


def test_plain_name_is_the_one_without_artist_file(box):
    box(words="크러쉬 가사")
    root = box(
        "가끔/다른가수//다른앨범///3:00",
        "다른가수-가끔",
        180,
        "가끔(다른가수)",
        "다른앨범",
        words="다른 가사",
    )
    r = read_inbox(root)
    assert [s.lyrics_raw for s in r.songs] == ["크러쉬 가사", "다른 가사"]


def test_two_songs_cannot_share_plain_name(box):
    box()
    root = box("가끔/다른가수//다른앨범///3:00", "다른가수-가끔", 180, None, "다른앨범")
    assert len(reasons(root)) == 2
    assert "가끔(다른가수).txt" in reasons(root)[1]


def test_same_title_is_noticed_even_if_not_listed_yet(box):
    root = box()
    (root / "노래" / "다른가수-가끔.mp3").write_bytes(mp3(180))
    assert "제목이 겹칩니다" in reasons(root)[0]


def test_one_picture_for_every_singer_on_the_album(box):
    for who in ("가", "나", "다"):
        root = box(
            f"너를 위해/{who}//너를 위해///3:00",
            f"{who}-너를 위해",
            180,
            None,
            "너를 위해",
        )
        (root / "가사" / f"너를 위해({who}).txt").write_text(who, encoding="utf-8")
    r = read_inbox(root)
    assert not r.problems
    assert {s.art for s in r.songs} == {JPEG}
    assert [s.lyrics_raw for s in r.songs] == ["가", "나", "다"]


def test_mac_decomposed_names_match(box):
    root = box(
        mp3_name=unicodedata.normalize("NFD", "Crush-가끔"),
        text=unicodedata.normalize("NFD", "가끔"),
    )
    assert not reasons(root)


@pytest.mark.parametrize(
    ("actual", "ok"), [(262.1, True), (263.9, True), (262, False), (264.1, False)]
)
def test_length_gap_must_be_under_one_second(box, actual, ok):
    why = reasons(box(sec=actual))  # 적은 길이는 4:23
    assert not why if ok else "초 다릅니다" in why[0]


def test_exactly_one_second_is_refused(box, monkeypatch):
    class Exact:
        def __init__(self, _):
            self.info = SimpleNamespace(length=264.0)

    monkeypatch.setattr(inbox, "MP3", Exact)
    assert "1.0초 다릅니다" in reasons(box())[0]


@pytest.mark.parametrize(
    ("missing", "word"),
    [
        ("mp3_name", "mp3가 없"),
        ("text", "가사 파일이 없"),
        ("art", "앨범아트 파일이 없"),
    ],
)
def test_missing_file_is_reported(box, missing, word):
    assert word in reasons(box(**{missing: None}))[0]


def test_duplicate_line_is_reported(box):
    box()
    assert "1번째 줄과 같은 곡" in reasons(box())[0]


def test_one_bad_song_does_not_stop_others(box):
    box(text=None)
    root = box("노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2")
    r = read_inbox(root)
    assert len(r.songs) == 1 and len(r.problems) == 1


# ── 가사 규칙


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("가\r\n나\r다", "가\n나\n다"),
        ("  가\u00a0\u3000나\t다  ", "가 나 다"),
        ("가\n\n\n\n나\n\n", "가\n\n나"),
        ("I’m “ok”", 'I\'m "ok"'),
        ("\ufeff가\u200b나", "가나"),
        (unicodedata.normalize("NFD", "가나"), "가나"),
        (" \n\t\n", ""),
        ("그래,\n가, 나.\n정말...\n왜?", "그래\n가, 나\n정말...\n왜?"),
    ],
)
def test_normalize(raw, want):
    assert rules.normalize(raw) == want
    assert rules.normalize(want) == want


def test_spelling_is_left_alone():
    assert rules.normalize("안되나요 바램") == "안되나요 바램"


@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "utf-16", "cp949"])
def test_decode_notepad_encodings(enc):
    assert rules.decode("가끔\n생각나".encode(enc)) == "가끔\n생각나"


def test_dropped_mp3_is_saved_as_a_new_file_only(box):
    from ptah.inbox import put_mp3

    root = box()
    saved = put_mp3(root, "아이유", "밤편지", mp3(253))
    assert saved == root / "노래" / "아이유-밤편지.mp3"
    with pytest.raises(Problem, match="이미 있습니다"):
        put_mp3(root, "Crush", "가끔", mp3(100))  # 있던 파일은 덮어쓰지 않는다
    with pytest.raises(Problem, match="읽을 수 없는"):
        put_mp3(root, "누구", "노래", b"not an mp3")
    assert not [p for p in (root / "노래").iterdir() if p.name.endswith(".part")]
