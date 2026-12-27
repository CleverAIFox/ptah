"""SSD와 폴더 찾기 시험."""

import unicodedata

import pytest

from ptah import cli, home


@pytest.fixture
def volumes(tmp_path, monkeypatch):
    monkeypatch.delenv("PTAH_HOME", raising=False)
    monkeypatch.setattr(home, "VOLUMES", tmp_path)
    return tmp_path


def make(root, *names):
    for name in names:
        (root / name).mkdir(parents=True)


@pytest.mark.parametrize("name", ["노래raw", "ptah"])
def test_found_by_folder_even_with_odd_names(volumes, name):
    make(volumes, "Macintosh HD", f"Fox' Ex SSD/{unicodedata.normalize('NFD', name)}")
    assert home.find_home() == volumes / "Fox' Ex SSD"


def test_none_and_two_are_refused(volumes, capsys):
    make(volumes, "USB/노래")  # 노래 폴더만으로는 정하지 않는다
    with pytest.raises(home.NoHome, match="찾지 못"):
        home.find_home()
    assert cli.main(["folders"]) == 1 and "SSD" in capsys.readouterr().out
    make(volumes, "a/노래raw", "b/노래raw")
    with pytest.raises(home.NoHome, match="여러 개"):
        home.find_home()


def test_own_disk_is_not_the_ssd(volumes, tmp_path_factory):
    mac = tmp_path_factory.mktemp("맥")
    make(mac, "ptah")
    (volumes / "Macintosh HD").symlink_to(mac)
    make(volumes, "SSD/노래raw")
    assert home.find_home() == volumes / "SSD"


def test_default_folders_with_decomposed_names(tmp_path):
    names = [unicodedata.normalize("NFD", n) for n in ("노래raw", "노래")]
    make(tmp_path, *names)
    where = home.folders(tmp_path)
    assert (where.raw, where.done) == tuple(tmp_path / n for n in names)


def test_changed_folders_survive_a_renamed_ssd(tmp_path):
    old = tmp_path / "옛 이름"
    make(old, "작업/새 노래", "media/완성")
    home.set_folders(old, old / "작업/새 노래", old / "media/완성")
    new = old.rename(tmp_path / "새 이름")
    where = home.folders(new)
    assert (where.raw, where.done) == (new / "작업/새 노래", new / "media/완성")


def test_folder_outside_the_ssd(tmp_path):
    make(tmp_path, "ssd/노래raw", "밖")
    ssd = tmp_path / "ssd"
    where = home.set_folders(ssd, tmp_path / "밖", ssd / "노래raw")
    assert where.raw == tmp_path / "밖"


@pytest.mark.parametrize("pair", [("a", "a"), ("a", "a/b"), ("a/b", "a"), ("a", "x")])
def test_bad_folders_are_refused(tmp_path, pair):
    make(tmp_path, "a/b")
    with pytest.raises(home.NoHome):
        home.set_folders(tmp_path, *(tmp_path / p for p in pair))
    assert not (tmp_path / "ptah").exists()
