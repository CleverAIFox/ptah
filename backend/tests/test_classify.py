"""넣은 파일을 네 갈래로 나누고 표기와 그림을 보관함에 맞추는 시험(ADR-0015).

보관함에는 붙지 않는다. 보관함의 모습(`Shelf`)과 소리 듣기(`Probe`)는 지어낸 것이다.
"""

import hashlib
from pathlib import Path

from fakes import JPEG, PNG, mp3

from ptah import classify
from ptah.classify import Answers, Heard, Known, Shelf, cut_for, length_problem, sort
from ptah.ingest import Basket
from ptah.library import Alias

ART = hashlib.sha256(JPEG).hexdigest()
OLD = "0" * 64  # 보관함 곡의 소리 지문


def known(
    track_id: int,
    title: str,
    artist: str,
    album: str = "보관 앨범",
    album_id: int = 1,
    art: str = ART,
    sound: str = OLD,
    ms: int = 180_000,
) -> Known:
    return Known(track_id, title, artist, album, album_id, art, sound, ms)


def shelf(*songs: Known, aliases: dict[str, Alias] | None = None) -> Shelf:
    return Shelf(list(songs), aliases or {})


def heard(sound: str = "새 소리", seconds: float = 180.0) -> classify.Probe:
    """mp3마다 같은 결과를 내는 귀. 이름에 `같은`이 있으면 보관함과 같은 소리다."""

    def probe(path: Path) -> Heard:
        return Heard(seconds, OLD if "같은" in path.name else sound, False)

    return probe


def folder(tmp_path: Path, lines: list[str], files: dict[str, bytes]) -> Basket:
    d = tmp_path / "넣을 곡"
    d.mkdir(parents=True, exist_ok=True)
    if lines:
        (d / "노래.txt").write_text("\n".join(lines), encoding="utf-8")
    for name, data in files.items():
        (d / name).write_bytes(data)
    b = Basket()
    b.add_paths(sorted(p for p in d.iterdir() if p.is_file()))
    return b


def go(b: Basket, s: Shelf, probe: classify.Probe | None = None) -> classify.Sorted:
    return sort(b.plan(), s, Answers(b.picks, b.kept), probe or heard())


def kinds(done: classify.Sorted) -> list[tuple[str, str]]:
    return sorted((r.kind, r.entry.title if r.entry else "") for r in done.rows)


def new_song(title: str, artist: str = "새가수", album: str = "새 앨범") -> list:
    """노래 목록 한 줄과 그 곡의 파일."""
    return [
        f"{title}/{artist}//{album}///3:00",
        {
            f"{artist}-{title}.mp3": mp3(180),
            f"{title}.txt": "가사".encode(),
            f"{album}.jpg": JPEG,
        },
    ]


def many(*songs: list) -> tuple[list[str], dict[str, bytes]]:
    lines: list[str] = []
    files: dict[str, bytes] = {}
    for line, f in songs:
        lines.append(line)
        files |= f
    return lines, files


# ── 네 갈래
def test_new_songs_and_a_swap_go_together(tmp_path: Path) -> None:
    lines, files = many(new_song("하나"), new_song("둘"))
    files["갑-가.mp3"] = mp3(180, take=3)  # 목록에 없고, 보관함 곡의 내려받은 이름
    done = go(folder(tmp_path, lines, files), shelf(known(1, "가", "갑")))
    assert kinds(done) == [("new", "둘"), ("new", "하나"), ("replace", "가")]
    assert [w.track_id for w in done.swaps] == [1]
    assert done.ready and classify.counted(done.rows) == "새 곡 2 · mp3 바꾸기 1"
    # 묶음에는 새 곡의 파일과 노래 목록만 간다. 바꿀 mp3는 가지 않는다
    assert "갑-가.mp3" not in {f.name for f in done.files}
    assert "노래.txt" in {f.name for f in done.files}


def test_download_copy_number_still_matches(tmp_path: Path) -> None:
    done = go(
        folder(tmp_path, [], {"갑-가 (2).mp3": mp3(180, take=3)}),
        shelf(known(1, "가", "갑")),
    )
    assert [w.track_id for w in done.swaps] == [1] and done.ready


def test_same_sound_is_left_out_and_kept(tmp_path: Path) -> None:
    lines, files = many(new_song("하나"))
    files["갑-가 같은.mp3"] = mp3(180)  # 이름은 맞지 않는다: 막는다
    files["갑-가.mp3"] = mp3(180)
    b = folder(tmp_path, lines, files)
    s = shelf(known(1, "가", "갑"))

    def probe(path: Path) -> Heard:
        return Heard(180, OLD if path.name == "갑-가.mp3" else "새 소리", False)

    done = go(b, s, probe)
    same = [r for r in done.rows if r.kind == "same"]
    assert len(same) == 1 and classify.SAME in same[0].notes
    assert "갑-가.mp3" in {f.name for f in done.left}  # 지우지 않고 남은 파일로 알린다
    assert not done.swaps
    assert not done.ready  # 어디에도 맞지 않는 파일이 있다
    assert {f.name for f in b.plan().files if f.id in done.unused} == {"갑-가 같은.mp3"}


def test_unmatched_file_blocks_start(tmp_path: Path) -> None:
    lines, files = many(new_song("하나"))
    files["모름-없는곡.mp3"] = mp3(180)
    done = go(folder(tmp_path, lines, files), shelf(known(1, "가", "갑")))
    assert done.unused and not done.ready


def test_listed_song_already_in_library_asks_replace_or_skip(tmp_path: Path) -> None:
    lines, files = many(new_song("가", "갑"))
    b = folder(tmp_path, lines, files)
    s = shelf(known(1, "가", "갑"))
    done = go(b, s)
    (row,) = done.rows
    assert row.kind == "decide" and done.open == 1 and not done.ready
    assert [v for v, _ in row.questions[0].options] == ["replace", "skip"]
    b.answer(row.questions[0].id, "replace")
    done = go(b, s)
    assert done.rows[0].kind == "replace" and [w.track_id for w in done.swaps] == [1]
    assert done.ready and not done.new
    b.answer(row.questions[0].id, "skip")
    done = go(b, s)
    assert done.rows[0].kind == "skip" and not done.swaps and not done.ready


def test_two_library_songs_with_the_same_file_name_ask(tmp_path: Path) -> None:
    s = shelf(known(1, "가", "갑"), known(2, "가", "갑 "))  # 이름 열쇠가 같다
    b = folder(tmp_path, [], {"갑-가.mp3": mp3(180, take=3)})
    done = go(b, s)
    (row,) = done.rows
    assert row.kind == "decide" and row.questions[0].kind == "match"
    b.answer(row.questions[0].id, "2")
    assert [w.track_id for w in go(b, s).swaps] == [2]


def test_hundred_new_and_two_swaps_pass_but_101_new_do_not(tmp_path: Path) -> None:
    s = shelf(known(1, "가", "갑"), known(2, "나", "갑"))
    songs = [new_song(f"곡{i:03}") for i in range(100)]
    lines, files = many(*songs)
    files |= {"갑-가.mp3": mp3(180, take=3), "갑-나.mp3": mp3(180, take=4)}
    done = go(folder(tmp_path, lines, files), s)
    assert len(done.new) == 100 and len(done.swaps) == 2 and done.ready
    lines, files = many(*songs, new_song("곡100"))
    done = go(folder(tmp_path / "더", lines, files), s)
    assert len(done.new) == 101 and not done.ready


# ── 앨범아트
def test_same_album_and_artist_uses_library_art_without_a_picture(
    tmp_path: Path,
) -> None:
    line, f = new_song("셋", "갑", "보관 앨범")
    del f["보관 앨범.jpg"]
    done = go(folder(tmp_path, [line], f), shelf(known(1, "가", "갑", album_id=7)))
    (row,) = done.rows
    assert row.art_album == 7 and classify.LIBRARY_ART in row.notes
    assert done.ready and done.new[0].art_album == 7


def test_slightly_different_picture_still_uses_library_art(tmp_path: Path) -> None:
    line, f = new_song("셋", "갑, 을", "보관 앨범")
    f["보관 앨범.jpg"] = JPEG + b"slightly"
    done = go(folder(tmp_path, [line], f), shelf(known(1, "가", "을", album_id=7)))
    assert done.rows[0].art_album == 7 and done.ready
    assert "보관 앨범.jpg" in {x.name for x in done.files}  # 쓰지 않은 그림도 지운다


def test_first_entered_song_decides_the_picture(tmp_path: Path) -> None:
    line, f = new_song("셋", "갑", "보관 앨범")
    s = shelf(
        known(9, "나", "갑", album_id=5, art="b" * 64),
        known(3, "가", "갑", album_id=4, art="a" * 64),
    )
    assert go(folder(tmp_path, [line], f), s).rows[0].art_album == 4


def test_same_album_name_other_artist_asks_once_per_album(tmp_path: Path) -> None:
    lines, files = many(
        new_song("셋", "병", "보관 앨범"), new_song("넷", "병", "보관 앨범")
    )
    files["보관 앨범.jpg"] = PNG  # 보관함 그림과 다르다
    b = folder(tmp_path, lines, files)
    s = shelf(known(1, "가", "갑", album_id=7))
    done = go(b, s)
    asks = [q for r in done.rows for q in r.questions if q.kind == "album"]
    assert len(asks) == 2 and done.open == 1  # 한 번만 정하면 된다
    b.answer(asks[0].id, "same")
    done = go(b, s)
    assert [r.art_album for r in done.rows] == [7, 7] and done.ready
    b.answer(asks[0].id, "different")
    done = go(b, s)
    assert [r.art_album for r in done.rows] == [None, None] and done.ready


def test_identical_picture_does_not_ask(tmp_path: Path) -> None:
    line, f = new_song("셋", "병", "보관 앨범")
    done = go(folder(tmp_path, [line], f), shelf(known(1, "가", "갑", album_id=7)))
    assert done.rows[0].art_album == 7 and not done.open


# ── 표기
def test_case_and_space_follow_the_library(tmp_path: Path) -> None:
    line, f = new_song("셋", "Nova Kim", "Blue  Night")
    b = folder(tmp_path, [line], f)
    s = shelf(known(1, "가", "nova kim", album="blue night"))
    done = go(b, s)
    row = done.rows[0]
    assert row.entry is not None
    assert (row.entry.artist, row.entry.album, row.entry.title) == (
        "nova kim",
        "blue night",
        "셋",  # 곡명은 바꾸지 않는다
    )
    assert [(r.before, r.after) for r in row.renames] == [
        ("Nova Kim", "nova kim"),
        ("Blue  Night", "blue night"),
    ]
    b.keep(row.renames[0].id, True)  # 그대로 두기
    row = go(b, s).rows[0]
    assert row.entry is not None and row.entry.artist == "Nova Kim"


def test_several_people_are_compared_one_by_one(tmp_path: Path) -> None:
    line, f = new_song("셋", "NOVA KIM, 처음, 을")
    done = go(folder(tmp_path, [line], f), shelf(known(1, "가", "Nova Kim, 을")))
    row = done.rows[0]
    assert row.entry is not None and row.entry.artist == "Nova Kim, 처음, 을"


def test_without_library_the_first_line_decides(tmp_path: Path) -> None:
    lines, files = many(new_song("하나", "Dawn Lee"), new_song("둘", "dawn lee"))
    done = go(folder(tmp_path, lines, files), shelf())
    assert sorted(r.entry.artist for r in done.rows if r.entry) == [
        "Dawn Lee",
        "Dawn Lee",
    ]


def test_parentheses_ask_and_the_answer_is_remembered(tmp_path: Path) -> None:
    line, f = new_song("셋", "가나(GANA)")
    b = folder(tmp_path, [line], f)
    s = shelf(known(1, "가", "가나"))
    done = go(b, s)
    q = next(q for q in done.rows[0].questions if q.kind == "artist")
    assert done.open == 1 and not done.ready
    b.answer(q.id, "가나")
    done = go(b, s)
    assert done.rows[0].entry is not None and done.rows[0].entry.artist == "가나"
    assert [(a.alias, a.artist) for a in done.aliases] == [("가나(GANA)", "가나")]
    b.answer(q.id, "")  # 다른 가수예요: 들어온 이름 그대로 적는다
    done = go(b, s)
    assert [(a.alias, a.artist) for a in done.aliases] == [("가나(GANA)", "가나(GANA)")]


def test_alias_table_is_used_without_asking(tmp_path: Path) -> None:
    line, f = new_song("셋", "가나(GANA)")
    s = shelf(
        known(1, "가", "가나"),
        aliases={"가나(gana)": Alias("가나(gana)", "가나(GANA)", "가나")},
    )
    done = go(folder(tmp_path, [line], f), s)
    assert done.rows[0].entry is not None and done.rows[0].entry.artist == "가나"
    assert not done.open and done.ready and not done.aliases


def test_unseen_artist_can_be_picked_but_need_not_be(tmp_path: Path) -> None:
    line, f = new_song("셋", "처음")
    b = folder(tmp_path, [line], f)
    s = shelf(known(1, "가", "갑"))
    done = go(b, s)
    q = done.rows[0].questions[0]
    assert q.kind == "unseen" and classify.NEW_ARTIST in q.text and not q.blocking
    assert done.ready and not done.aliases  # 고르지 않으면 새 가수, 적지 않는다
    b.answer(q.id, "갑")
    done = go(b, s)
    assert done.rows[0].entry is not None and done.rows[0].entry.artist == "갑"
    assert [(a.alias, a.artist) for a in done.aliases] == [("처음", "갑")]


def test_hints_ask_but_never_merge(tmp_path: Path) -> None:
    line, f = new_song("셋", "GANA")
    b = folder(tmp_path, [line], f)
    s = shelf(known(1, "가", "가나"))
    done = sort(b.plan(), s, Answers(), heard(), lambda name: ["가나"])
    assert done.rows[0].entry is not None and done.rows[0].entry.artist == "GANA"
    assert done.open == 1 and not done.ready
    waiting = sort(b.plan(), s, Answers(), heard(), lambda name: None)
    assert waiting.waiting == 1 and waiting.ready  # 확인이 끝나지 않아도 막지 않는다


def test_pairing_uses_names_before_renaming(tmp_path: Path) -> None:
    line, f = new_song("셋", "Nova Kim")  # 파일은 `Nova Kim-셋.mp3`
    done = go(folder(tmp_path, [line], f), shelf(known(1, "가", "nova kim")))
    assert done.rows[0].mp3 is not None and done.ready


# ── 길이
def test_length_after_48k_is_told_before_start() -> None:
    assert length_problem(Heard(181.02, "", True), 180_000) == (
        "48kHz로 맞추면 1.02초 길어요. 뒤를 0.1초 잘라 주세요"
    )
    assert length_problem(Heard(178.8, "", True), 180_000) == (
        "48kHz로 맞추면 1.20초 짧아요. 적은 길이를 확인해 주세요"
    )
    assert length_problem(Heard(180.9, "", True), 180_000) is None
    assert cut_for(1.0) == 0.1 and cut_for(1.25) == 0.3


def test_swap_with_wrong_length_is_told(tmp_path: Path) -> None:
    b = folder(tmp_path, [], {"갑-가.mp3": mp3(180, take=3)})
    done = go(b, shelf(known(1, "가", "갑")), heard(seconds=182.5))
    assert done.rows[0].problems == ["적은 길이와 mp3 길이가 2.5초 달라요"]
    assert not done.swaps and not done.ready


def test_view_hides_inner_numbers(tmp_path: Path) -> None:
    b = folder(tmp_path, [], {"갑-가.mp3": mp3(180, take=3)})
    view = go(b, shelf(known(4321, "가", "갑"))).rows[0].view()
    assert "4321" not in str(view) and view["kind"] == "replace"
