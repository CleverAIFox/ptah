"""새 판 알림과 바꾸기. 인터넷 없이, GitHub의 답을 지어내서 본다."""

import base64
import hashlib
import json
import urllib.error
from pathlib import Path

import pytest

from ptah import update

DATA = b"zip bytes"
DIGEST = hashlib.sha256(DATA).hexdigest()


def asset(**over):
    a = {
        "name": "Ptah-1.0.1-mac.zip",
        "uploader": {"login": "github-actions[bot]"},
        "digest": f"sha256:{DIGEST}",
        "url": "https://api.github.com/x",
    }
    return a | over


def attestation(
    digest=DIGEST, path=update.WORKFLOW, repo="https://github.com/CleverAIFox/ptah"
):
    statement = {
        "subject": [{"name": "Ptah-1.0.1-mac.zip", "digest": {"sha256": digest}}],
        "predicate": {
            "buildDefinition": {
                "externalParameters": {"workflow": {"path": path, "repository": repo}}
            }
        },
    }
    payload = base64.b64encode(json.dumps(statement).encode()).decode()
    return {"bundle": {"dsseEnvelope": {"payload": payload}}}


def release(tag, **over):
    return {"tag_name": tag, "draft": False, "assets": [asset()]} | over


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        ("1.0.0", "1.0.1"),
        ("1.0.0", "1.1.0"),
        ("1.9.0", "1.10.0"),
        ("1.0.0-rc.1", "1.0.0"),
        ("1.0.0-rc.1", "1.0.0-rc.2"),
        ("1.0.0-rc.2", "1.0.0-rc.10"),
        ("v1.0.0", "v2.0.0"),
    ],
)
def test_versions_compare(older, newer):
    a, b = update.parse(older), update.parse(newer)
    assert a is not None and b is not None
    assert a < b


def test_bad_tag_is_not_a_version():
    assert update.parse("latest") is None
    assert update.parse("1.0") is None


def test_full_app_sees_only_full_releases():
    got = update.newest("1.0.0", [release("v1.1.0-rc.1"), release("v1.0.1")])
    assert got is not None and got["tag_name"] == "v1.0.1"


def test_test_app_sees_test_releases():
    got = update.newest("1.0.0-rc.1", [release("v1.0.0-rc.2"), release("v0.9.0")])
    assert got is not None and got["tag_name"] == "v1.0.0-rc.2"


def test_drafts_and_older_are_skipped():
    assert (
        update.newest(
            "1.0.0",
            [release("v1.0.1", draft=True), release("v0.9.0"), release("v1.0.0")],
        )
        is None
    )


def test_running_from_repo_never_offers(monkeypatch):
    monkeypatch.setattr(update, "version", lambda: None)
    assert update.check() == {"now": "개발판", "new": None}


def test_no_internet_is_silent(monkeypatch):
    monkeypatch.setattr(update, "version", lambda: "1.0.0")

    def offline(url):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(update, "_get", offline)
    assert update.check() == {"now": "1.0.0", "new": None}


def test_check_offers_newer(monkeypatch):
    monkeypatch.setattr(update, "version", lambda: "1.0.0")
    monkeypatch.setattr(update, "_get", lambda url: [release("v1.0.1")])
    assert update.check() == {"now": "1.0.0", "new": "1.0.1"}


def test_release_without_app_zip_is_not_offered(monkeypatch):
    monkeypatch.setattr(update, "version", lambda: "1.0.0")
    monkeypatch.setattr(
        update,
        "_get",
        lambda url: [release("v1.0.1", assets=[asset(name="notes.txt")])],
    )
    assert update.check()["new"] is None


def test_trusted_when_built_here(monkeypatch):
    monkeypatch.setattr(update, "_get", lambda url: {"attestations": [attestation()]})
    update.trust(asset(), DATA)


@pytest.mark.parametrize(
    ("the_asset", "found", "why"),
    [
        (asset(uploader={"login": "someone"}), [attestation()], "깃액션이 올린"),
        (asset(digest="sha256:" + "0" * 64), [attestation()], "지문"),
        (asset(), [attestation(path=".github/workflows/other.yml")], "release.yml"),
        (asset(), [attestation(repo="https://github.com/someone/ptah")], "release.yml"),
        (asset(), [attestation(digest="0" * 64)], "release.yml"),
        (asset(), [], "release.yml"),
    ],
)
def test_not_trusted(monkeypatch, the_asset, found, why):
    monkeypatch.setattr(update, "_get", lambda url: {"attestations": found})
    with pytest.raises(update.NotTrusted, match=why):
        update.trust(the_asset, DATA)


def test_no_attestation_is_not_trusted(monkeypatch):
    def missing(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(update, "_get", missing)
    with pytest.raises(update.NotTrusted, match="404"):
        update.trust(asset(), DATA)


def test_tampered_bytes_are_not_trusted(monkeypatch):
    monkeypatch.setattr(update, "_get", lambda url: {"attestations": [attestation()]})
    with pytest.raises(update.NotTrusted, match="지문"):
        update.trust(asset(), DATA + b"!")


def make_app(where: Path, mark: str) -> Path:
    (where / "Contents").mkdir(parents=True)
    (where / "Contents" / "mark").write_text(mark)
    return where


def test_swap_keeps_previous(tmp_path):
    current = make_app(tmp_path / "Applications" / "Ptah.app", "old")
    new = make_app(tmp_path / "new" / "Ptah.app", "new")
    keep = tmp_path / "support" / "previous" / "Ptah.app"
    update.swap(current, new, keep)
    assert (current / "Contents" / "mark").read_text() == "new"
    assert (keep / "Contents" / "mark").read_text() == "old"


def test_failed_swap_restores_old_app(tmp_path, monkeypatch):
    current = make_app(tmp_path / "Applications" / "Ptah.app", "old")
    new = make_app(tmp_path / "new" / "Ptah.app", "new")
    keep = tmp_path / "support" / "previous" / "Ptah.app"

    def half_then_fail(src, dst):
        Path(dst).mkdir()
        raise OSError("disk full")

    monkeypatch.setattr(update.shutil, "move", half_then_fail)
    with pytest.raises(OSError):
        update.swap(current, new, keep)
    assert (current / "Contents" / "mark").read_text() == "old"
    assert not keep.exists()


def test_install_refuses_untrusted_and_keeps_app(tmp_path, monkeypatch):
    current = make_app(tmp_path / "Ptah.app", "old")
    monkeypatch.setattr(update, "version", lambda: "1.0.0")
    monkeypatch.setattr(update, "app_path", lambda: current)
    monkeypatch.setattr(update, "_download", lambda url: DATA)

    def get(url):
        if "attestations" in url:
            return {
                "attestations": [attestation(repo="https://github.com/someone/ptah")]
            }
        return [release("v1.0.1")]

    monkeypatch.setattr(update, "_get", get)
    got = update.install()
    assert got == {"ok": False, "why": update.TRUST_FAILED}
    assert (current / "Contents" / "mark").read_text() == "old"


def test_install_from_repo_is_refused(monkeypatch):
    monkeypatch.setattr(update, "version", lambda: None)
    assert update.install()["ok"] is False


def test_failed_swap_shows_no_error_text(tmp_path, monkeypatch, caplog):
    current = make_app(tmp_path / "Ptah.app", "old")
    monkeypatch.setattr(update, "version", lambda: "1.0.0")
    monkeypatch.setattr(update, "app_path", lambda: current)

    def broken(url):
        raise OSError("/secret/path: Permission denied")

    monkeypatch.setattr(update, "_download", broken)
    monkeypatch.setattr(update, "_get", lambda url: [release("v1.0.1")])
    got = update.install()
    assert got == {"ok": False, "why": update.SWAP_FAILED}
    assert "secret" in caplog.text  # 원문은 기록에만 남는다


def test_untrusted_shows_no_error_text(tmp_path, monkeypatch):
    current = make_app(tmp_path / "Ptah.app", "old")
    monkeypatch.setattr(update, "version", lambda: "1.0.0")
    monkeypatch.setattr(update, "app_path", lambda: current)
    monkeypatch.setattr(update, "_download", lambda url: DATA)

    def get(url):
        if "attestations" in url:
            return {"attestations": []}
        return [release("v1.0.1")]

    monkeypatch.setattr(update, "_get", get)
    assert update.install() == {"ok": False, "why": update.TRUST_FAILED}
