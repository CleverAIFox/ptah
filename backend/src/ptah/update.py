"""새 판 알림과 바꾸기(ADR-0010). 저절로 바꾸지 않고, 사용자가 누를 때만 바꾼다.

새 판은 GitHub 릴리스에서 묻는다. 인터넷이 없으면 조용히 없다고 한다.
받은 파일은 깃액션이 만든 것인지 본 뒤에만 바꾼다.

- 릴리스의 zip을 올린 것이 `github-actions[bot]`이다.
- 받은 바이트의 sha256이 GitHub가 적어 둔 지문(digest)과 같다.
- 그 지문에 대한 빌드 증명(artifact attestation)이 있고,
  이 저장소의 release.yml이 만든 것이다.
  증명의 서명까지 풀어 보지는 않는다. GitHub API(TLS)가 준 증명을 믿는다.
- 새 앱이 `--check`로 스스로 돈다.

하나라도 아니면 바꾸지 않는다. 바꾸는 중에 실패하면 옛 앱을 제자리에 되돌린다.
DB는 앱 밖(Application Support)에 있어 앱을 바꿔도 남는다.
"""

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPO = "CleverAIFox/ptah"
API = f"https://api.github.com/repos/{REPO}"
WORKFLOW = ".github/workflows/release.yml"
log = logging.getLogger("ptah.update")
BOT = "github-actions[bot]"
TIMEOUT = 8


def version() -> str | None:
    """돌고 있는 앱의 판. 저장소에서 돌리면(개발판) 없다."""
    if not getattr(sys, "frozen", False):
        return None
    info = Path(sys.executable).resolve().parents[1] / "Info.plist"
    try:
        import plistlib

        return plistlib.loads(info.read_bytes()).get("CFBundleShortVersionString")
    except OSError, ValueError:
        return None


def app_path() -> Path | None:
    """돌고 있는 Ptah.app. 저장소에서 돌리면 없다."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve().parents[2]


def parse(tag: str) -> tuple[tuple[int, ...], tuple[object, ...]] | None:
    """v1.2.3, 1.2.3-rc.1을 견줄 수 있게. 정식판이 같은 번호의 시험판보다 새것이다."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?", tag)
    if not m:
        return None
    core = tuple(int(x) for x in m.groups()[:3])
    pre = m[4]
    if pre is None:
        return core, (1,)
    parts = tuple((0, int(p)) if p.isdigit() else (1, p) for p in pre.split("."))
    return core, (0, *parts)


def is_test(tag: str) -> bool:
    """시험판(1.0.0-rc.1처럼 - 뒤가 붙은 것)인지."""
    return "-" in tag


def _get(url: str) -> object:
    request = urllib.request.Request(
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": "ptah-app"}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.load(response)


def newest(now: str, releases: list[dict]) -> dict | None:
    """지금보다 새 릴리스. 정식판 앱은 정식판만, 시험판 앱은 시험판도 본다."""
    mine = parse(now)
    if mine is None:
        return None
    best = None
    for r in releases:
        tag = r.get("tag_name", "")
        got = parse(tag)
        if got is None or r.get("draft") or (is_test(tag) and not is_test(now)):
            continue
        if got > mine and (best is None or got > parse(best["tag_name"])):  # type: ignore[operator]
            best = r
    return best


def _asset(release: dict) -> dict | None:
    for a in release.get("assets", []):
        if re.fullmatch(r"Ptah-.+-mac\.zip", a.get("name", "")):
            return a
    return None


def check() -> dict[str, object]:
    """화면이 켜질 때 부른다. 실패하면 조용히 새 판이 없다고 한다."""
    now = version()
    if now is None:
        return {"now": "개발판", "new": None}
    try:
        releases = _get(f"{API}/releases?per_page=20")
    except urllib.error.URLError, TimeoutError, ValueError, OSError:
        return {"now": now, "new": None}
    found = newest(now, releases if isinstance(releases, list) else [])
    if found is None or _asset(found) is None:
        return {"now": now, "new": None}
    return {"now": now, "new": found["tag_name"].removeprefix("v")}


# 화면에 보이는 말. 무엇이 안 됐고 무엇을 하면 되는지만 적는다. 원문은 기록에만 남긴다
TRUST_FAILED = (
    "깃액션이 만든 판인지 확인하지 못해 바꾸지 않았어요. 지금 앱은 그대로예요"
)
SWAP_FAILED = (
    "새 판을 받거나 바꾸지 못했어요. 지금 앱은 그대로예요. "
    "인터넷을 확인하고 다시 눌러 주세요"
)


class NotTrusted(Exception):
    """깃액션이 만든 것인지 확인하지 못했다."""


def trust(asset: dict, data: bytes) -> None:
    """받은 zip이 이 저장소의 release.yml이 만든 것인지 본다. 아니면 NotTrusted."""
    if (asset.get("uploader") or {}).get("login") != BOT:
        raise NotTrusted("깃액션이 올린 파일이 아닙니다")
    digest = hashlib.sha256(data).hexdigest()
    if asset.get("digest") != f"sha256:{digest}":
        raise NotTrusted("받은 파일의 지문이 릴리스와 다릅니다")
    try:
        found = _get(f"{API}/attestations/sha256:{digest}")
    except urllib.error.HTTPError as e:
        raise NotTrusted(f"빌드 증명이 없습니다({e.code})") from e
    for one in (found or {}).get("attestations", []):  # type: ignore[union-attr]
        statement = _statement(one)
        subjects = {
            s.get("digest", {}).get("sha256") for s in statement.get("subject", [])
        }
        workflow = (
            statement.get("predicate", {})
            .get("buildDefinition", {})
            .get("externalParameters", {})
            .get("workflow", {})
        )
        if (
            digest in subjects
            and workflow.get("path") == WORKFLOW
            and workflow.get("repository", "")
            .rstrip("/")
            .endswith(f"github.com/{REPO}")
        ):
            return
    raise NotTrusted("이 저장소의 release.yml이 만든 증명이 없습니다")


def _statement(attestation: dict) -> dict:
    try:
        envelope = attestation["bundle"]["dsseEnvelope"]
        return json.loads(base64.b64decode(envelope["payload"]))
    except KeyError, ValueError, TypeError:
        return {}


def _download(url: str) -> bytes:
    request = urllib.request.Request(
        url, headers={"Accept": "application/octet-stream", "User-Agent": "ptah-app"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def swap(current: Path, new: Path, keep: Path) -> None:
    """옛 앱을 keep으로 옮기고 새 앱을 제자리에 둔다.

    중간에 실패하면 옛 앱을 되돌린다.
    """
    if keep.exists():
        shutil.rmtree(keep)  # 그 앞의 판. 바로 앞 판 하나만 남긴다
    keep.parent.mkdir(parents=True, exist_ok=True)
    os.rename(current, keep)
    try:
        shutil.move(new, current)
    except BaseException:
        if current.exists():
            shutil.rmtree(current)
        os.rename(keep, current)
        raise


def install() -> dict[str, object]:
    """사용자가 눌렀을 때. 확인한 새 판으로 바꾼다. 다시 켜면 새 판이다."""
    now, current = version(), app_path()
    if now is None or current is None:
        return {"ok": False, "why": "저장소에서 돌리는 개발판은 바꾸지 않습니다"}
    try:
        found = newest(now, _get(f"{API}/releases?per_page=20"))  # type: ignore[arg-type]
        asset = _asset(found) if found else None
        if asset is None:
            return {"ok": False, "why": "새 판이 없습니다"}
        data = _download(asset["url"])
        trust(asset, data)
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "new.zip"
            zip_path.write_bytes(data)
            subprocess.run(["ditto", "-x", "-k", zip_path, tmp], check=True)
            new = Path(tmp) / "Ptah.app"
            subprocess.run(["codesign", "--verify", "--deep", new], check=True)
            subprocess.run(
                [new / "Contents" / "MacOS" / "Ptah", "--check"],
                check=True,
                timeout=120,
            )
            keep = (
                Path.home()
                / "Library"
                / "Application Support"
                / "Ptah"
                / "previous"
                / "Ptah.app"
            )
            swap(current, new, keep)
    except NotTrusted as e:
        log.warning("새 판을 믿지 못함: %s", e)
        return {"ok": False, "why": TRUST_FAILED}
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        subprocess.SubprocessError,
    ):
        log.exception("새 판으로 바꾸지 못함")
        return {"ok": False, "why": SWAP_FAILED}
    return {"ok": True, "new": found["tag_name"].removeprefix("v")}  # type: ignore[index]
