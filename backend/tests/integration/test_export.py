"""완성된 mp3를 고른 폴더로 내려받는다."""

import os

import pytest
from fakes import songs, spelling

from ptah import cli, cloud, export, finish, register

pytestmark = pytest.mark.usefixtures("stamped")
NAMES = ["Tokki-말랑.mp3", "나-노래2.mp3"]


@pytest.fixture
def done(store, box):
    """완성본이 있는 두 곡. 셋째 곡은 아직 완성하지 않았다."""
    box()
    root = box("노래2/나//앨범2///3:00", "나-노래2", 180, "노래2", "앨범2")
    for song in songs(root):
        register.save(store, song)
    list(register.polish_all(store, spelling(), "m"))
    assert [m.did for m in finish.finish_all(store)] == ["만듦", "만듦"]
    root = box("노래3/다//앨범3///3:00", "다-노래3", 180, "노래3", "앨범3")
    register.save(store, songs(root)[2])
    return store


@pytest.fixture
def out(tmp_path_factory):
    return tmp_path_factory.mktemp("내보낼 곳")


def leftovers(folder):
    return [p.name for p in folder.iterdir() if p.name.endswith(".part")]


def sent(store, folder, ids=None, *, overwrite=False):
    items = export.finished(store, ids)
    return [
        (s.name, s.did)
        for s in export.export(store, items, folder, overwrite=overwrite)
    ]


def test_all_finished_songs_are_exported_and_match_r2(done, out):
    assert sent(done, out) == [(n, "받음") for n in NAMES]
    assert sorted(p.name for p in out.iterdir()) == NAMES
    keys = {i.name: i.key for i in export.finished(done)}
    for name in NAMES:
        assert cloud.sha256_file(out / name) == keys[name]  # R2에 있는 것과 같다
    assert leftovers(out) == []


def test_only_picked_songs_are_exported(done, out):
    assert sent(done, out, [2, 3]) == [("나-노래2.mp3", "받음")]  # 3은 완성본이 없다
    assert [p.name for p in out.iterdir()] == ["나-노래2.mp3"]


def test_existing_files_are_skipped_unless_overwrite(done, out):
    (out / "Tokki-말랑.mp3").write_bytes(b"mine")
    items = export.finished(done)
    assert export.existing(items, out) == ["Tokki-말랑.mp3"]
    assert sent(done, out) == [
        ("Tokki-말랑.mp3", "건너뜀"),
        ("나-노래2.mp3", "받음"),
    ]
    assert (out / "Tokki-말랑.mp3").read_bytes() == b"mine"
    assert sent(done, out, overwrite=True) == [(n, "받음") for n in NAMES]
    assert cloud.sha256_file(out / "Tokki-말랑.mp3") == items[0].key
    assert leftovers(out) == []


def test_broken_download_leaves_no_part_file(done, out, monkeypatch):
    real = cloud.Store.download
    calls = []

    def download(self, key, target):
        calls.append(key)
        if len(calls) == 1:
            target.write(b"half")
            raise cloud.CloudProblem("받은 파일이 올린 파일과 달라요. 다시 해 보세요")
        return real(self, key, target)

    monkeypatch.setattr(cloud.Store, "download", download)
    got = list(export.export(done, export.finished(done), out, overwrite=False))
    assert [(s.name, s.did) for s in got] == [
        ("Tokki-말랑.mp3", "실패"),
        ("나-노래2.mp3", "받음"),
    ]
    assert got[0].why == "받은 파일이 올린 파일과 달라요. 다시 해 보세요"
    assert sorted(p.name for p in out.iterdir()) == ["나-노래2.mp3"]


def test_offline_stops_the_rest_and_leaves_nothing(done, out, monkeypatch):
    def download(self, key, target):
        target.write(b"half")
        raise cloud.Offline()

    monkeypatch.setattr(cloud.Store, "download", download)
    got = list(export.export(done, export.finished(done), out, overwrite=False))
    assert [(s.name, s.did, s.why) for s in got] == [
        ("Tokki-말랑.mp3", "실패", cloud.OFFLINE)
    ]
    assert list(out.iterdir()) == []


def test_part_file_is_gone_even_while_the_next_song_waits(done, out, monkeypatch):
    """실패를 알린 때에 이미 임시 파일이 없다.

    다음 곡을 받기 전에 멈춰도 남지 않는다.
    """

    def download(self, key, target):
        target.write(b"half")
        raise cloud.CloudProblem("다시 해 보세요")

    monkeypatch.setattr(cloud.Store, "download", download)
    first = next(export.export(done, export.finished(done), out, overwrite=False))
    assert first.did == "실패" and leftovers(out) == []


def test_missing_folder_says_so(done, tmp_path):
    with pytest.raises(cloud.CloudProblem, match="고른 폴더가 없어요"):
        sent(done, tmp_path / "없는 폴더")


@pytest.mark.parametrize("mode", [0o500, 0])
def test_folder_we_cannot_write_shows_a_reason(done, out, mode):
    os.chmod(out, mode)
    try:
        got = list(export.export(done, export.finished(done), out, overwrite=False))
    finally:
        os.chmod(out, 0o755)
    assert {(s.did, s.why) for s in got} == {
        ("실패", "이 폴더에 쓸 수 없어요. 다른 폴더를 골라 주세요")
    }
    assert list(out.iterdir()) == []


def test_export_command(done, out, capsys):
    (out / "Tokki-말랑.mp3").write_bytes(b"mine")
    assert cli.main(["export", str(out)]) == 0
    said = capsys.readouterr().out
    assert "이미 있는 파일 1개는 건너뛰어요. 바꾸려면 --overwrite" in said
    assert "받음 1, 건너뜀 1, 실패 0" in said
    assert cli.main(["export", str(out), "Tokki - 말랑", "--overwrite"]) == 0
    assert "받음 1, 건너뜀 0, 실패 0" in capsys.readouterr().out
    assert cloud.sha256_file(out / "Tokki-말랑.mp3") == export.finished(done)[0].key
    assert cli.main(["export", str(out), "없는 가수 - 없는 곡"]) == 1
    assert "내보낼 완성 mp3가 없어요" in capsys.readouterr().out
