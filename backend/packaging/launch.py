"""묶은 앱의 입구. 묶음 안의 화면을 쓰게 한 뒤 앱을 켠다.

`--check`는 창 없이 묶음이 제대로 됐는지만 본다. 깃액션이 만든 앱을 이것으로 확인한다.
"""

import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    base = Path(sys._MEIPASS)  # pyright: ignore[reportAttributeAccessIssue]
    os.environ.setdefault("PTAH_SCREEN", str(base / "screen"))
    # Finder로 켜면 PATH에 Homebrew가 없다. ollama를 켜야 할 때 찾도록 더한다
    path = os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin").split(":")
    extra = [p for p in ("/opt/homebrew/bin", "/usr/local/bin") if p not in path]
    os.environ["PATH"] = ":".join([*extra, *path])


def check() -> int:
    """분석기, 표, 화면이 묶음 안에서 도는지. 진짜 DB와 SSD는 쓰지 않는다."""
    import tempfile

    from ptah import api, db
    from ptah.layout import space

    assert space("할수 있어") == "할 수 있어", "분석기"
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["PTAH_DB"] = str(Path(tmp) / "check_test.sqlite3")
        home = Path(tmp) / "SSD"
        home.mkdir()
        assert db.prepare(home).startswith("새로 만듦"), "표"
        assert db.backup(home).exists(), "백업"
    assert (api.SCREEN / "index.html").is_file(), "화면"
    assert (api.SCREEN / "brand" / "ptah-light.svg").is_file(), "로고"
    print("✓ 묶음 확인: 분석기, 표, 백업, 화면, 로고")
    return 0


if "--check" in sys.argv:
    sys.exit(check())

from ptah.app import main  # noqa: E402

sys.exit(main())
