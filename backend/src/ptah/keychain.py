"""macOS 키체인에 값을 넣고 읽는다. 값을 출력하거나 파일, 명령 인자에 남기지 않는다.

`security -i`의 표준 입력으로만 넘긴다(명령 인자는 `ps`에 보인다).
`security -i`는 한 줄을 4KB 남짓에서 자르므로, 긴 값(지갑 zip 등)은
``<이름>.1``, ``<이름>.2``…에 나눠 넣고 ``<이름>``에는 ``parts:<개수>``를 둔다.
"""

from __future__ import annotations

import os
import shutil
import subprocess

_PART = 3000
_MARK = "parts:"


class KeychainProblem(Exception):
    """키체인에 넣거나 읽지 못했다."""


def _tool() -> str:
    tool = shutil.which("security")
    if tool is None:
        raise KeychainProblem("키체인을 쓸 수 없어요(macOS가 아님)")
    return tool


def _get(name: str) -> str | None:
    found = subprocess.run(
        [_tool(), "find-generic-password", "-s", name, "-w"],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    return found.stdout.rstrip("\n") if found.returncode == 0 else None


def read(name: str) -> str | None:
    """값. 없으면 None."""
    if shutil.which("security") is None:
        return None
    head = _get(name)
    if head is None or not head.startswith(_MARK):
        return head
    parts = [_get(f"{name}.{i}") for i in range(1, int(head[len(_MARK) :]) + 1)]
    if any(p is None for p in parts):
        raise KeychainProblem(f"{name}의 조각이 빠졌어요")
    return "".join(p or "" for p in parts)


def _put(name: str, value: str) -> None:
    if any(c in value for c in '"\\\n\r'):
        raise KeychainProblem(
            "따옴표, 역빗금, 줄 바꿈은 넣지 않아요. base64로 바꿔 넣어 주세요"
        )
    account = os.environ.get("USER", "ptah")
    line = f'add-generic-password -U -s {name} -a {account} -w "{value}"\n'
    done = subprocess.run(
        [_tool(), "-i"], input=line.encode(), capture_output=True, check=False
    )
    if done.returncode != 0 or _get(name) != value:
        raise KeychainProblem(f"{name}: 키체인에 넣지 못했어요")


def write(name: str, value: str) -> None:
    """값을 넣는다. 있으면 바꾼다. 길면 나눠 넣는다."""
    remove(name)
    if len(value) <= _PART:
        _put(name, value)
        return
    parts = [value[i : i + _PART] for i in range(0, len(value), _PART)]
    for i, part in enumerate(parts, 1):
        _put(f"{name}.{i}", part)
    _put(name, f"{_MARK}{len(parts)}")


def remove(name: str) -> None:
    """값과 조각을 지운다. 없으면 넘어간다."""
    head = _get(name)
    count = int(head[len(_MARK) :]) if head and head.startswith(_MARK) else 0
    for item in [name, *(f"{name}.{i}" for i in range(1, count + 1))]:
        subprocess.run(
            [_tool(), "delete-generic-password", "-s", item],
            capture_output=True,
            check=False,
        )
