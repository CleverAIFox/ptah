"""멈춘 DB 깨우기와 지갑 파일. 진짜 오라클 없이 본다(멈춘 DB로는 §8에서 본다)."""

import io
import os
import stat
import zipfile
from pathlib import Path

import pytest

from ptah import oracle


class Client:
    def __init__(self, states: list[str]) -> None:
        self.states = states
        self.started = 0

    def get_autonomous_database(self, _db_id: str) -> object:
        now = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return type("R", (), {"data": type("D", (), {"lifecycle_state": now})})()

    def start_autonomous_database(self, _db_id: str) -> None:
        self.started += 1


def test_wakes_stopped_db() -> None:
    said: list[tuple[str, float]] = []
    client = Client(["STOPPED", "STOPPED", "STARTING", "STARTING", "AVAILABLE"])
    oracle.wake("db", lambda t, d: said.append((t, d)), client, sleep=lambda _s: None)
    assert client.started == 1
    assert said[0] == (oracle.WAKING, 0.05) and said[-1] == (oracle.WAKING, 1.0)
    assert [d for _, d in said] == sorted(d for _, d in said)


def test_already_awake_does_nothing() -> None:
    client = Client(["AVAILABLE"])
    oracle.wake("db", None, client, sleep=lambda _s: None)
    assert client.started == 0


def test_gives_up_after_wait() -> None:
    t = iter(range(0, 10_000, 100))
    with pytest.raises(oracle.Asleep, match="깨지 않았어요"):
        oracle.wake(
            "db",
            None,
            Client(["STOPPED", "STARTING"]),
            lambda _s: None,
            lambda: next(t),
        )


@pytest.mark.parametrize("bad", ["TERMINATED", "UNAVAILABLE"])
def test_refuses_odd_states(bad: str) -> None:
    with pytest.raises(oracle.Asleep, match="깨울 수 없는"):
        oracle.wake("db", None, Client([bad]), sleep=lambda _s: None)


def test_wallet_is_owner_only_and_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oracle, "CACHE", tmp_path)
    stale = tmp_path / "wallet-999999999"
    stale.mkdir()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ewallet.pem", "pem")
        z.writestr("tnsnames.ora", "tns")
        z.writestr("cwallet.sso", "not needed")
    folder = oracle._wallet_dir(buf.getvalue())
    assert not stale.exists()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert sorted(p.name for p in folder.iterdir()) == ["ewallet.pem", "tnsnames.ora"]
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in folder.iterdir())
    assert folder.name == f"wallet-{os.getpid()}"
