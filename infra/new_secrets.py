"""오라클에 쓸 비밀값을 무작위로 만들어 키체인에 넣는다. 값은 보이지 않고 길이만 보인다.

    python3 infra/new_secrets.py            # 없는 것만 만든다
    python3 infra/new_secrets.py --again    # 있는 것도 새로 만든다(재발급)

값은 명령 인자로 넘기지 않는다(`ps`에 보임). `security -i`의 표준 입력으로만 넘긴다.
비밀번호는 오라클 Autonomous DB 규칙을 따른다: 12~30자, 대문자·소문자·숫자 하나 이상,
따옴표 없음, 사용자 이름을 담지 않음(manage-users-create.html, About User Passwords).
API 서명 키는 RSA 2048 PEM을 base64 한 줄로 담는다. 공개 키는 앱 IAM 사용자에 올린다.
"""

from __future__ import annotations

import base64
import os
import secrets
import string
import subprocess
import sys

PASSWORDS = {  # 키체인 이름 → 그 비밀번호를 쓰는 DB 사용자
    "ptah-db-admin-password": "ADMIN",
    "ptah-db-owner-password": "PTAH_OWNER",
    "ptah-db-app-password": "PTAH_APP",
}
API_KEY = "ptah-oci-api-key"
LENGTH = 24
ALPHABET = string.ascii_letters + string.digits


def password(user: str) -> str:
    """규칙에 맞을 때까지 다시 뽑는다."""
    while True:
        p = "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))
        if (
            any(c.isupper() for c in p)
            and any(c.islower() for c in p)
            and any(c.isdigit() for c in p)
            and user.lower() not in p.lower()
            and "admin" not in p.lower()
        ):
            return p


def api_key() -> str:
    """RSA 2048 개인 키(PEM)를 만들어 base64 한 줄로 돌려준다."""
    pem = subprocess.run(
        ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
        check=True,
        capture_output=True,
    ).stdout
    return base64.b64encode(pem).decode()


def exists(name: str) -> bool:
    """키체인에 그 이름이 있는지. 값은 읽지 않는다."""
    return (
        subprocess.run(
            ["security", "find-generic-password", "-s", name], capture_output=True
        ).returncode
        == 0
    )


def store(name: str, value: str) -> None:
    """값을 표준 입력으로만 넘긴다. -U는 있으면 바꾼다."""
    account = os.environ.get("USER", "ptah")
    line = f'add-generic-password -U -s {name} -a {account} -w "{value}"\n'
    done = subprocess.run(["security", "-i"], input=line.encode(), capture_output=True)
    if done.returncode != 0 or not exists(name):
        sys.exit(f"{name}: 키체인에 넣지 못함")


def main() -> None:
    """없는 것만 만든다. --again이면 있는 것도 새로 만든다."""
    again = "--again" in sys.argv
    wanted = {
        **{n: (lambda u=u: password(u)) for n, u in PASSWORDS.items()},
        API_KEY: api_key,
    }
    for name, make in wanted.items():
        if exists(name) and not again:
            print(f"{name}: 이미 있음(그대로 둠)")
            continue
        value = make()
        store(name, value)
        print(f"{name}: 넣음, {len(value)}자")


if __name__ == "__main__":
    main()
