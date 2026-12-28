"""키체인: 긴 값은 나눠 넣고 그대로 읽는다. 시험용 이름만 쓰고 지운다."""

import base64
import os
import shutil

import pytest

from ptah import keychain

pytestmark = pytest.mark.skipif(
    shutil.which("security") is None or bool(os.environ.get("CI")),
    reason="macOS 키체인이 있는 곳에서만",
)
NAME = "ptah-test-throwaway"


def test_long_value_round_trip() -> None:
    value = base64.b64encode(os.urandom(30_000)).decode()
    try:
        keychain.write(NAME, value)
        assert keychain.read(NAME) == value
        keychain.write(NAME, "short")  # 조각을 남기지 않고 바꾼다
        assert keychain.read(NAME) == "short"
        assert keychain.read(f"{NAME}.1") is None
    finally:
        keychain.remove(NAME)
    assert keychain.read(NAME) is None


def test_refuses_quotes() -> None:
    with pytest.raises(keychain.KeychainProblem, match="base64"):
        keychain.write(NAME, 'a"b')
