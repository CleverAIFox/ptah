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
    """분석기, 잠금, 화면, 48kHz 변환이 묶음 안에서 도는지.

    보관함과 열쇠는 쓰지 않는다.
    """
    import tempfile

    from ptah import ingest, resample, server, turn
    from ptah.layout import space

    assert space("할수 있어") == "할 수 있어", "분석기"
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["PTAH_STATE"] = tmp
        turn.take_turn("묶음 확인").close()
        assert ingest.is_list("곡/가수//앨범///4:23"), "노래 목록"
    assert resample.CONVERTER, "48kHz 변환 도구"
    assert (server.SCREEN / "index.html").is_file(), "화면"
    assert (server.SCREEN / "brand" / "ptah-light.svg").is_file(), "로고"
    _clients()
    print(
        "✓ 묶음 확인: 분석기, 잠금, 노래 목록, 48kHz 변환, 화면, 로고,"
        " 오라클 DB·Object Storage·허깅페이스 연결 도구"
    )
    return 0


def _clients() -> None:
    """보관함에 붙는 도구를 네트워크 없이 만들어 본다.

    오라클 thin 모드는 풀을 만들 때 cryptography를 불러온다. 묶음에 빠지면
    앱을 켤 때 「보관함을 열지 못했어요」가 된다(rc.4 첫 판에서 본 일).
    """
    import oci
    import oracledb
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from huggingface_hub import HfApi

    pool = oracledb.create_pool(
        user="u", password="p", dsn="127.0.0.1:9/none", min=0, max=1
    )
    pool.close()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    config = {
        "user": "ocid1.user.oc1..check",
        "tenancy": "ocid1.tenancy.oc1..check",
        "fingerprint": ":".join(["00"] * 16),
        "region": "ap-tokyo-1",
        "key_content": pem,
    }
    oci.object_storage.ObjectStorageClient(config)
    HfApi(token="check")


if "--check" in sys.argv:
    sys.exit(check())

from ptah.app import main  # noqa: E402

sys.exit(main())
