"""확인 도장. 도장 없는 곡은 가사와 mp3로 넘어가지 않는다.

번호 규칙(1부터 빈틈없이, 지운 번호부터, 실패한 곡은 번호를 남기지 않음)과 도장을 지우는
트리거는 D1이 지킨다. 그 시험은 `worker/test/schema.test.ts`의 8과 9에 있다.
"""

from fakes import PNG, songs, spelling

from ptah import cli, finish, register


def load(store, root):
    return [register.save(store, song) for song in songs(root)]


def stamps(store):
    return [
        bool(r["verified"]) for r in (store.one("song", track_id=n) for n in ids(store))
    ]


def ids(store):
    return sorted(r["track_id"] for r in store.rows("songs"))


def test_nothing_moves_without_a_stamp(store, box):
    root = box(line="말랑/Tokki//말랑 - Single///4:23////벅스")
    load(store, root)
    [(track_id, line)] = register.unverified(store)
    assert line == "말랑/Tokki//말랑 - Single///4:23////벅스"
    assert list(register.polish_all(store, spelling(), "m")) == []
    assert register.verify(store, [track_id]) == []
    assert register.unverified(store) == []
    assert len(list(register.polish_all(store, spelling(), "m"))) == 1
    assert len(list(finish.finish_all(store))) == 1
    register.update(  # 표기를 고치면 다시 확인한다
        store,
        track_id,
        title="말랑",
        artist="Tokki",
        album="말랑 - Single",
        duration_ms=263000,
        source="애플",
        lyrics_raw="첫 줄\n둘째 줄",
    )
    assert list(finish.finish_all(store)) == []


def test_new_album_clears_the_stamp(store, box):
    root = box()
    load(store, root)
    register.verify(store, [register.unverified(store)[0][0]])
    (root / "말랑 - Single.jfif").write_bytes(PNG)
    assert load(store, root) == ["고침"] and stamps(store) == [False]


def test_one_wrong_number_stamps_nothing(store, box):
    load(store, box())
    track_id = register.unverified(store)[0][0]
    assert register.verify(store, [track_id, 999]) == [999]
    assert stamps(store) == [False]


def test_verify_command_says_what_is_left(store, box, capsys):
    box()
    load(store, box("노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2"))
    first = register.unverified(store)[0][1]
    assert cli.main(["verify", first, "없는 가수 - 없는 곡"]) == 1
    said = capsys.readouterr().out
    assert (
        "확인을 기다리는 곡에 없어 아무것도 찍지 않았어요: 없는 가수 - 없는 곡" in said
    )
    assert len(register.unverified(store)) == 2  # 하나라도 없으면 아무것도 찍지 않는다
    assert cli.main(["verify", first]) == 0
    assert "✓ 확인 1, 남은 곡 1" in capsys.readouterr().out
    assert cli.main(["unverified"]) == 0
    assert capsys.readouterr().out == "노래2/나//앨범2///3:00////애플\n"  # 번호 없음


def test_numbers_have_no_holes_and_album_is_stored_once(store, box):
    for title in ("하나", "둘"):
        root = box(f"{title}/가//앨범///3:00", f"가-{title}", 180, title, "앨범")
    for _ in range(3):
        load(store, root)
    root = box("셋/가//앨범///3:00", "가-셋", 180, "셋", "앨범")
    load(store, root)
    assert ids(store) == [1, 2, 3]
    status = store.one("status")
    assert (status["songs"], status["albums"]) == (3, 1)
    assert store.one("album_art", album_id=1) is not None
