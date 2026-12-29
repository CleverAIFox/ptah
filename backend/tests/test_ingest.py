"""고른 파일을 가리고 곡마다 짝짓는 시험과 가사 규칙 시험. 저장소에는 붙지 않는다."""

import os
import unicodedata
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fakes import JPEG, PNG, files, mp3

from ptah import ingest
from ptah import lyrics as rules
from ptah.ingest import Basket, Entry, Picked, Planned, Problem, key, parse_line


def entry(s: Planned) -> Entry:
    assert s.entry is not None
    return s.entry


def it(p: Picked | None) -> Picked:
    assert p is not None
    return p


def basket(*paths):
    """고른 파일을 받은 바구니. 폴더를 주면 그 안의 파일을 다 고른 것으로 본다."""
    b = Basket()
    for p in paths:
        b.add_paths(files(p) if p.is_dir() else [p])
    return b


def plan(*paths):
    return basket(*paths).plan()


def reasons(*paths):
    return [why for s in plan(*paths).bad() for why in s.problems]


def made_up(
    folder: Path,
    title: str = "말랑바위",
    artist: str = "토끼구름",
    album: str = "은빛서랍",
    sec: int = 200,
    words: str | None = "지어낸 첫 줄\n지어낸 둘째 줄",
    lyrics_name: str | None = None,
    with_mp3: bool = True,
    with_art: bool = True,
) -> str:
    """지어낸 곡 한 벌을 폴더에 쓰고 노래 목록의 한 줄을 돌려준다."""
    folder.mkdir(parents=True, exist_ok=True)
    if with_mp3:
        (folder / f"{artist}-{title}.mp3").write_bytes(mp3(sec))
    if words is not None:
        (folder / f"{lyrics_name or title}.txt").write_text(words, encoding="utf-8")
    if with_art:
        (folder / f"{album}.jpg").write_bytes(JPEG)
    return f"{title}/{artist}//{album}///{sec // 60}:{sec % 60:02}"


def write_list(path, *lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ── 한 줄 읽기


def test_line_defaults_to_apple():
    e = parse_line("말랑/Tokki//말랑 - Single///4:23")
    assert (e.title, e.artist, e.album, e.duration_ms, e.source) == (
        "말랑",
        "Tokki",
        "말랑 - Single",
        263000,
        "애플",
    )


def test_line_with_other_source():
    e = parse_line("고요물결/새벽여우//낮달상자 둘///4:03////벅스")
    assert (e.album, e.duration_ms, e.source) == ("낮달상자 둘", 243000, "벅스")


def test_bugs_title_with_parentheses_and_comma():
    line = (
        "솜구름 (Rock ver.) (지어낸 판 한국어)/모래늑대"
        "//솜구름 (流星, 지어낸 판) (스페셜 리패키지)///4:30////벅스"
    )
    e = parse_line(line)
    assert e.title == "솜구름 (Rock ver.) (지어낸 판 한국어)"
    assert e.album == "솜구름 (流星, 지어낸 판) (스페셜 리패키지)"


@pytest.mark.parametrize("source", ["애플", "벅스"])
def test_every_source_is_readable(source):
    assert parse_line(f"가/나//다///3:00////{source}").source == source


def test_slash_in_artist_is_solved_by_mp3_name():
    line = "번개북/XY/ZW//천둥상자///4:52"
    e = parse_line(line, {key("XY ZW-번개북")})
    assert (e.title, e.artist) == ("번개북", "XY/ZW")
    with pytest.raises(Problem):
        parse_line(line, set())


@pytest.mark.parametrize(
    "line",
    [
        "말랑/Tokki//말랑",
        "말랑//앨범///4:23",
        "말랑/Tokki/앨범///4:23",
        "말랑/Tokki//앨범///4:73",
        "/Tokki//앨범///4:23",
        "말랑/Tokki//앨범///4:23////유튜브",
    ],
)
def test_broken_line_is_rejected(line):
    with pytest.raises(Problem):
        parse_line(line)


# ── 파일 가리기: 이름이 아니라 내용과 줄 모양으로


def test_mixed_pick_is_sorted_by_kind(tmp_path):
    line = made_up(tmp_path)
    write_list(tmp_path / "아무 이름.txt", line)
    (tmp_path / "그림.png").write_bytes(PNG)
    b = basket(tmp_path)
    kinds = sorted((p.name, p.kind) for p in b.files)
    assert kinds == [
        ("그림.png", "art"),
        ("말랑바위.txt", "lyrics"),
        ("아무 이름.txt", "list"),
        ("은빛서랍.jpg", "art"),
        ("토끼구름-말랑바위.mp3", "mp3"),
    ]
    assert b.refused == []


def test_list_is_known_by_line_shape_not_name(tmp_path):
    """이름이 `노래.txt`여도 가사 모양이면 가사, 아무 이름이어도 목록 모양이면 목록."""
    line = made_up(tmp_path, words=None)
    (tmp_path / "노래.txt").write_text("지어낸 가사\n둘째 줄", encoding="utf-8")
    write_list(tmp_path / "가사.txt", line, "", "고요물결/새벽여우//낮달상자///3:10")
    b = basket(tmp_path)
    assert {p.name: p.kind for p in b.files if p.path and p.path.suffix == ".txt"} == {
        "노래.txt": "lyrics",
        "가사.txt": "list",
    }


def test_text_with_a_few_list_like_lines_is_lyrics(tmp_path):
    words = "지어낸 줄\n또 지어낸 줄\n가/나//다///3:00"
    (tmp_path / "말랑바위.txt").write_text(words, encoding="utf-8")
    assert [p.kind for p in basket(tmp_path).files] == ["lyrics"]


@pytest.mark.parametrize("name", ["소리.wav", "소리.flac", "문서.pdf", "노래.m4a"])
def test_unknown_kinds_are_named_and_refused(tmp_path, name):
    (tmp_path / name).write_bytes(b"something")
    b = basket(tmp_path / name)
    assert b.files == []
    assert b.refused == [(name, ingest.KINDS)]


def test_folder_and_fake_picture_are_refused(tmp_path):
    (tmp_path / "안쪽").mkdir()
    (tmp_path / "가짜.jpg").write_bytes(b"<html>")
    b = Basket()
    b.add_paths([tmp_path / "안쪽", tmp_path / "가짜.jpg"])
    assert [n for n, _ in b.refused] == ["안쪽", "가짜.jpg"]
    assert "폴더" in b.refused[0][1] and "JPEG나 PNG" in b.refused[1][1]


def test_hidden_mac_files_are_ignored(tmp_path):
    (tmp_path / ".DS_Store").write_bytes(b"x")
    (tmp_path / "._토끼구름-말랑바위.mp3").write_bytes(b"x")
    b = basket(tmp_path)
    assert (b.files, b.refused) == ([], [])


def test_same_file_twice_is_kept_once(tmp_path):
    made_up(tmp_path)
    b = basket(tmp_path)
    b.add_paths(files(tmp_path))
    assert len(b.files) == 3


def test_files_are_only_read(tmp_path):
    """고른 파일은 옮기거나 고치지 않는다."""
    write_list(tmp_path / "목록.txt", made_up(tmp_path))
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in files(tmp_path)}
    assert plan(tmp_path).ready
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in files(tmp_path)} == (
        before
    )


def test_no_folder_names_are_needed(tmp_path):
    """파일이 어느 폴더에 흩어져 있어도, 폴더 이름이 무엇이어도 같게 짝짓는다."""
    line = made_up(tmp_path / "노래", words=None, with_art=False)
    made_up(tmp_path / "앨범아트" / "깊이", words=None, with_mp3=False)
    (tmp_path / "가사raw").mkdir()
    (tmp_path / "가사raw" / "말랑바위.txt").write_text("지어낸 가사", "utf-8")
    write_list(tmp_path / "아무데나" / "x.txt", line)
    p = plan(
        tmp_path / "노래",
        tmp_path / "앨범아트" / "깊이",
        tmp_path / "가사raw",
        tmp_path / "아무데나",
    )
    assert p.ready
    s = p.songs[0]
    assert (it(s.mp3).name, it(s.lyrics).name, it(s.art).name) == (
        "토끼구름-말랑바위.mp3",
        "말랑바위.txt",
        "은빛서랍.jpg",
    )


# ── 짝짓기


def test_title_only_lyrics_work_when_title_is_unique(box):
    p = plan(box())
    assert p.ready and it(p.songs[0].lyrics).text == "첫 줄\n둘째 줄"


def test_pairs_by_name_not_by_order(tmp_path):
    first = made_up(tmp_path, "하늘서랍", "가나다", "첫 앨범", 200, "하늘 가사")
    second = made_up(tmp_path, "바다서랍", "라마바", "둘째 앨범", 230, "바다 가사")
    write_list(tmp_path / "목록.txt", second, first)  # 파일 이름 차례와 거꾸로 적는다
    p = plan(tmp_path)
    assert p.ready
    got = [
        (entry(s).title, it(s.mp3).name, it(s.lyrics).text, it(s.art).name)
        for s in p.songs
    ]
    assert got == [
        ("바다서랍", "라마바-바다서랍.mp3", "바다 가사", "둘째 앨범.jpg"),
        ("하늘서랍", "가나다-하늘서랍.mp3", "하늘 가사", "첫 앨범.jpg"),
    ]


def test_plain_name_is_the_one_without_artist_file(box):
    box(words="토끼구름 가사")
    root = box(
        "말랑/다른가수//다른앨범///3:00",
        "다른가수-말랑",
        180,
        "말랑(다른가수)",
        "다른앨범",
        words="다른 가사",
    )
    p = plan(root)
    assert p.ready
    assert [it(s.lyrics).text for s in p.songs] == ["토끼구름 가사", "다른 가사"]


def test_two_songs_cannot_share_plain_name(box):
    box()
    root = box("말랑/다른가수//다른앨범///3:00", "다른가수-말랑", 180, None, "다른앨범")
    bad = plan(root).bad()
    assert len(bad) == 2
    said = {entry(s).artist: " ".join(s.problems) for s in bad}
    assert "말랑(Tokki).txt" in said["Tokki"]
    assert "말랑(다른가수).txt" in said["다른가수"]


def test_same_title_is_noticed_even_if_not_listed_yet(box):
    root = box()
    (root / "다른가수-말랑.mp3").write_bytes(mp3(180))
    assert "제목이 같은 곡" in reasons(root)[0]


def test_one_picture_for_every_singer_on_the_album(box):
    for who in ("가", "나", "다"):
        root = box(
            f"너를 위해/{who}//너를 위해///3:00",
            f"{who}-너를 위해",
            180,
            f"너를 위해({who})",
            None,
            words=who,
        )
    (root / "너를 위해.jfif").write_bytes(JPEG)
    p = plan(root)
    assert p.ready
    assert {it(s.art).name for s in p.songs} == {"너를 위해.jfif"}
    assert [it(s.lyrics).text for s in p.songs] == ["가", "나", "다"]


def test_mac_decomposed_names_match(box):
    root = box(
        mp3_name=unicodedata.normalize("NFD", "Tokki-말랑"),
        text=unicodedata.normalize("NFD", "말랑"),
    )
    assert not reasons(root)


@pytest.mark.parametrize(
    ("actual", "ok"), [(262.1, True), (263.9, True), (262, False), (264.1, False)]
)
def test_length_gap_must_be_under_one_second(box, actual, ok):
    why = reasons(box(sec=actual))  # 적은 길이는 4:23
    assert not why if ok else "초 달라요" in why[0]


def exactly(seconds):
    class Exact:
        def __init__(self, _):
            self.info = SimpleNamespace(length=seconds)

    return Exact


@pytest.mark.parametrize("seconds", [264.0, 262.0])
def test_exactly_one_second_is_refused(box, monkeypatch, seconds):
    monkeypatch.setattr(ingest, "MP3", exactly(seconds))
    assert "1.0초 달라요" in reasons(box())[0]


@pytest.mark.parametrize("seconds", [263.999, 262.001])
def test_just_under_one_second_is_fine(box, monkeypatch, seconds):
    monkeypatch.setattr(ingest, "MP3", exactly(seconds))
    assert reasons(box()) == []


@pytest.mark.parametrize(
    ("missing", "word"),
    [
        ("mp3_name", "mp3가 없어요"),
        ("text", "가사가 없어요"),
        ("art", "앨범아트가 없어요"),
    ],
)
def test_missing_file_is_reported(box, missing, word):
    assert word in reasons(box(**{missing: None}))[0]


def test_duplicate_line_is_reported(box):
    box()
    assert "같은 곡이 목록에 두 번 있어요" in " ".join(reasons(box()))


def test_one_bad_song_holds_back_every_song(box):
    """안 맞는 곡이 하나라도 있으면 맞는 곡도 넣지 않는다. 안 맞는 곡이 먼저 온다."""
    box(text=None)
    root = box("노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2")
    p = plan(root)
    assert not p.ready
    assert [(entry(s).title, bool(s.problems)) for s in p.songs] == [
        ("말랑", True),
        ("노래2", False),
    ]


def test_broken_line_is_a_song_with_a_reason(tmp_path):
    write_list(tmp_path / "목록.txt", made_up(tmp_path), "모양이 틀린 줄///3:00")
    p = plan(tmp_path)
    assert not p.ready
    [bad] = p.bad()
    assert bad.entry is None and bad.line == "모양이 틀린 줄///3:00"
    assert "목록.txt 2번째 줄" in bad.problems[0]


def test_nothing_to_put_in_is_not_ready(tmp_path):
    made_up(tmp_path)
    p = plan(tmp_path)
    assert (p.songs, p.ready) == ([], False)
    assert len(p.unused) == 3  # 목록이 없으면 모든 파일이 짝 없이 남는다


# ── 붙여 넣기, 여러 곡의 가사, 직접 고르기


def test_pasted_list_and_pasted_lyrics(tmp_path):
    line = made_up(tmp_path, words=None)
    b = basket(tmp_path)
    b.paste("list", line)
    b.paste("lyrics", "[말랑바위/토끼구름]\n붙여 넣은 첫 줄\n둘째 줄")
    p = b.plan()
    assert p.ready
    assert it(p.songs[0].lyrics).text == "붙여 넣은 첫 줄\n둘째 줄"
    assert {f.kind for f in p.files} == {"list", "lyrics", "mp3", "art"}


def test_pasted_lyrics_without_a_head_waits_to_be_assigned(tmp_path):
    write_list(tmp_path / "목록.txt", made_up(tmp_path, words=None))
    b = basket(tmp_path)
    b.paste("lyrics", "머리 없는 가사")
    p = b.plan()
    [pasted] = [f for f in p.files if f.kind == "lyrics"]
    assert pasted.id in p.unused and "가사가 없어요" in p.songs[0].problems
    b.assign(pasted.id, p.songs[0].key)
    p = b.plan()
    assert p.ready and it(p.songs[0].lyrics).text == "머리 없는 가사"
    assert p.unused == set()


def test_blank_paste_adds_nothing():
    b = Basket()
    b.paste("lyrics", "  \n ")
    assert b.files == []


def test_many_songs_in_one_lyrics_file(tmp_path):
    a = made_up(tmp_path, "하늘서랍", "가나다", "첫 앨범", 200, None)
    c = made_up(tmp_path, "바다서랍", "라마바", "둘째 앨범", 230, None)
    write_list(tmp_path / "목록.txt", a, c)
    (tmp_path / "모은 가사.txt").write_text(
        "[바다서랍/라마바]\n바다 첫 줄\n바다 둘째 줄\n\n[하늘서랍/가나다]\n하늘 가사\n",
        encoding="utf-8",
    )
    b = basket(tmp_path)
    names = sorted(p.name for p in b.files if p.kind == "lyrics")
    assert names == [
        "모은 가사.txt [바다서랍/라마바]",
        "모은 가사.txt [하늘서랍/가나다]",
    ]
    p = b.plan()
    assert p.ready
    assert {entry(s).title: it(s.lyrics).text for s in p.songs} == {
        "하늘서랍": "하늘 가사",
        "바다서랍": "바다 첫 줄\n바다 둘째 줄",
    }


def test_unmatched_files_are_assigned_by_the_user(tmp_path):
    write_list(tmp_path / "목록.txt", made_up(tmp_path, with_mp3=False, with_art=False))
    (tmp_path / "녹음 0001.mp3").write_bytes(mp3(200))
    (tmp_path / "IMG_0001.png").write_bytes(PNG)
    b = basket(tmp_path)
    p = b.plan()
    [song] = p.songs
    assert {"mp3가 없어요", "앨범아트가 없어요"} <= {
        w.split(".")[0] for w in song.problems
    }
    loose = {f.name: f.id for f in p.files if f.id in p.unused}
    assert set(loose) == {"녹음 0001.mp3", "IMG_0001.png"}
    for file_id in loose.values():
        b.assign(file_id, song.key)
    p = b.plan()
    assert p.ready and (it(p.songs[0].mp3).name, it(p.songs[0].art).name) == (
        "녹음 0001.mp3",
        "IMG_0001.png",
    )
    with pytest.raises(Problem, match="없는 파일"):
        b.assign("없는-파일", song.key)


def test_two_candidates_are_not_guessed(tmp_path):
    write_list(tmp_path / "목록.txt", made_up(tmp_path))
    (tmp_path / "은빛서랍.png").write_bytes(PNG)
    [why] = reasons(tmp_path)
    assert "앨범아트 파일이 여러 개예요" in why


def test_fix_a_line_and_remove_a_song(tmp_path):
    made_up(tmp_path)
    other = made_up(tmp_path, "바다서랍", "라마바", "둘째 앨범", 230, "바다 가사")
    write_list(tmp_path / "목록.txt", "말랑바위/토끼구름//은빛서랍///9:59", other)
    b = basket(tmp_path)
    [bad] = b.plan().bad()
    assert "초 달라요" in bad.problems[0]
    b.fix(bad.key, Entry("말랑바위", "토끼구름", "은빛서랍", 200_000, "애플"))
    p = b.plan()
    assert p.ready and len(p.songs) == 2
    assert {s.key: entry(s).duration_ms for s in p.songs}[bad.key] == 200_000
    b.remove(bad.key)
    p = b.plan()
    assert p.ready and [entry(s).title for s in p.songs] == ["바다서랍"]


def test_one_song_with_pasted_lyrics(tmp_path):
    made_up(tmp_path, words=None)
    b = basket(tmp_path)
    song = b.one(
        Entry("말랑바위", "토끼구름", "은빛서랍", 200_000, "벅스"), "붙인 가사"
    )
    p = b.plan()
    assert p.ready
    [s] = p.songs
    assert (s.key, entry(s).source, it(s.lyrics).text) == (song, "벅스", "붙인 가사")
    assert (it(s.mp3).name, it(s.art).name) == ("토끼구름-말랑바위.mp3", "은빛서랍.jpg")


def test_one_song_with_a_lyrics_file(tmp_path):
    made_up(tmp_path, words="파일 가사")
    b = basket(tmp_path)
    b.one(Entry("말랑바위", "토끼구름", "은빛서랍", 200_000, "애플"), "")
    p = b.plan()
    assert p.ready and it(p.songs[0].lyrics).text == "파일 가사"


def test_clear_starts_over_but_the_version_still_grows(tmp_path):
    write_list(tmp_path / "목록.txt", made_up(tmp_path))
    b = basket(tmp_path)
    version = b.version
    b.clear()
    assert (b.files, b.plan().songs) == ([], [])
    assert b.version > version


def test_plan_view_matches_the_screen(tmp_path):
    write_list(tmp_path / "목록.txt", made_up(tmp_path))
    b = basket(tmp_path)
    got = ingest.view(b.plan({("토끼구름", "말랑바위")}), b.version)
    [song] = cast("list[dict[str, object]]", got["songs"])
    assert song == {
        "key": song["key"],
        "title": "말랑바위",
        "artist": "토끼구름",
        "album": "은빛서랍",
        "length": "3:20",
        "source": "애플",
        "mp3": "토끼구름-말랑바위.mp3",
        "lyrics": "말랑바위.txt",
        "art": "은빛서랍.jpg",
        "mp3Seconds": 200.0,
        "quality": None,  # 320kbps
        "rate": None,  # 48kHz
        "exists": True,
        "problems": [],
    }
    assert got["refused"] == [] and got["version"] == b.version


def test_plan_shows_bitrate_below_320_without_blocking(tmp_path):
    """320kbps가 아니면 실제 값을 보인다. 막지 않는다(ADR-0014 음질 알림)."""
    import subprocess

    write_list(tmp_path / "목록.txt", made_up(tmp_path))
    mp3 = tmp_path / "토끼구름-말랑바위.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=200",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            str(mp3),
        ],
        check=True,
        capture_output=True,
    )
    plan = basket(tmp_path).plan()
    assert plan.ready and plan.songs[0].view()["quality"] == "192kbps예요"


# ── 읽을 수 없는 파일


@pytest.fixture
def locked():
    """권한을 뺀 파일. 시험이 끝나면 되돌려 임시 폴더를 지울 수 있게 한다."""
    done = []

    def lock(path):
        os.chmod(path, 0)
        done.append(path)
        return path

    yield lock
    for path in done:
        os.chmod(path, 0o644)


@pytest.mark.parametrize(
    "name", ["토끼구름-말랑바위.mp3", "말랑바위.txt", "은빛서랍.jpg"]
)
def test_unreadable_file_shows_a_reason(tmp_path, locked, name):
    write_list(tmp_path / "목록.txt", made_up(tmp_path))
    locked(tmp_path / name)
    b = basket(tmp_path)
    assert b.refused == [(name, ingest.NO_READ)]
    assert not b.plan().ready


def test_mp3_locked_after_it_was_picked(tmp_path, locked):
    write_list(tmp_path / "목록.txt", made_up(tmp_path))
    b = basket(tmp_path)
    locked(tmp_path / "토끼구름-말랑바위.mp3")
    [bad] = b.plan().bad()
    assert bad.problems == [ingest.NO_READ]


def test_missing_file_shows_a_reason(tmp_path):
    b = Basket()
    b.add_paths([tmp_path / "없는-파일.mp3"])
    assert b.refused[0][0] == "없는-파일.mp3" and "찾지 못했어요" in b.refused[0][1]


def test_not_an_mp3_shows_a_reason(tmp_path):
    line = made_up(tmp_path)
    (tmp_path / "토끼구름-말랑바위.mp3").write_bytes(b"not an mp3")
    write_list(tmp_path / "목록.txt", line)
    [bad] = plan(tmp_path).bad()
    assert bad.problems == ["mp3로 읽을 수 없는 파일이에요"]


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
    assert rules.decode("말랑\n생각나".encode(enc)) == "말랑\n생각나"


@pytest.mark.parametrize("enc", ["utf-16", "cp949"])
def test_notepad_lyrics_file_is_read(tmp_path, enc):
    write_list(tmp_path / "목록.txt", made_up(tmp_path, words=None))
    (tmp_path / "말랑바위.txt").write_bytes("지어낸 가사\n둘째 줄".encode(enc))
    p = plan(tmp_path)
    assert p.ready and it(p.songs[0].lyrics).text == "지어낸 가사\n둘째 줄"


def test_slot_decides_what_a_text_is(tmp_path):
    """곡 정보 칸에 놓은 txt는 목록, 가사 칸에 놓은 txt는 가사다.

    놓기와 알림의 차례는 아무래도 된다.
    """
    from ptah.ingest import Basket

    words = tmp_path / "말랑.txt"
    words.write_text("말랑/Tokki//말랑 - Single///4:23", encoding="utf-8")
    b = Basket()
    b.add_paths([words], "lyrics")  # 목록처럼 보여도 가사 칸에서 골랐다
    assert [p.kind for p in b.files] == ["lyrics"]
    b.hint("list", ["말랑.txt"])  # 이미 온 파일을 다시 가른다
    assert [p.kind for p in b.files] == ["list"]
    other = tmp_path / "가사.txt"
    other.write_text("첫 줄/둘째 줄//셋째///1:00", encoding="utf-8")
    b.hint("lyrics", ["가사.txt"])  # 알림이 먼저 오고
    b.add_paths([other])  # 파일이 뒤에 온다
    assert sorted(p.kind for p in b.files) == ["list", "lyrics"]
