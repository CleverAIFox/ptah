"""저장소(로컬 Worker)까지 쓰는 시험. 시험마다 비운 저장소에서 시작한다.

진짜 Cloudflare와 진짜 열쇠는 쓰지 않는다.
"""

import pytest

from ptah.cloud import step


@pytest.fixture
def stamped(store, monkeypatch):
    """넣는 곡마다 확인 도장까지 찍는다. 확인 단계를 보지 않는 시험이 쓴다."""
    from ptah import cli, register

    real = register.save

    def save(s, song, **kw):
        done = real(s, song, **kw)
        ids = [r["track_id"] for r in s.rows("unverified")]
        if ids:
            s.run(step("verify", ids=ids))
        return done

    monkeypatch.setattr(cli, "ask_judge", lambda: lambda *_: "맞음")
    monkeypatch.setattr(cli, "unload", lambda _: None)
    monkeypatch.setattr(register, "save", save)
    monkeypatch.setattr(cli, "save", save)
    return store
