"""Ptah.app을 만든다. 맥에서만 돈다. 깃액션의 맥 러너와 손으로 만들 때 같은 것을 쓴다.

    uv run --with pyinstaller python packaging/build.py --version 1.0.0

만든 앱은 backend/.build/dist/Ptah.app이다.
앱 안에 진짜 곡, 가사, 그림, DB가 없는지 파일 목록으로 본다.
"""

import argparse
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
ROOT = BACKEND.parent
FRONT = ROOT / "frontend"
BUNDLE_ID = "io.github.cleveraifox.ptah"

# 앱 안에 있으면 안 되는 것. 그림은 로고와 라이브러리의 것만 된다(allowed_picture)
FORBIDDEN_SUFFIX = {
    ".mp3",
    ".m4a",
    ".sqlite3",
    ".sqlite",
    ".db",
    ".dump",
    ".jfif",
    ".jpg",
    ".jpeg",
    ".part",
    ".lrc",
}
FORBIDDEN_NAME = {"노래.txt", "folders.json", ".env"}


def run(*args: str | Path | int, cwd: Path = BACKEND) -> None:
    """명령을 보이고 돌린다. 실패하면 멈춘다."""
    print("$", *args, flush=True)
    subprocess.run([str(a) for a in args], cwd=cwd, check=True)


def icon(work: Path) -> Path:
    """Aind 로고 ptah-512.png로 맥 아이콘을 만든다.

    로고는 화면을 만들 때 받은 것(frontend/brand.ts)을 쓴다.
    """
    png = FRONT / "dist" / "brand" / "ptah-512.png"
    iconset = work / "Ptah.iconset"
    iconset.mkdir(parents=True, exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = size * scale
            if px > 512:
                continue
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            run("sips", "-z", px, px, png, "--out", iconset / name)
    out = work / "Ptah.icns"
    run("iconutil", "-c", "icns", iconset, "-o", out)
    return out


def allowed_picture(path: Path) -> bool:
    """로고와 라이브러리가 가진 그림만 된다."""
    parts = path.parts
    return (
        "brand" in parts
        or path.suffix in (".icns",)
        or any(p in parts for p in ("webview", "PyObjCTools"))
    )


def audit(app: Path) -> list[str]:
    """앱 안에 들어가면 안 되는 파일."""
    bad = []
    for path in app.rglob("*"):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        picture = suffix in (".png", ".gif", ".webp") and not allowed_picture(path)
        if suffix in FORBIDDEN_SUFFIX or path.name in FORBIDDEN_NAME or picture:
            bad.append(str(path.relative_to(app)))
    return bad


def licenses(work: Path) -> Path:
    """앱에 넣을 고지와 라이선스 전문(packaging/THIRD_PARTY_NOTICES.md)."""
    import site

    out = work / "licenses"
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(HERE / "THIRD_PARTY_NOTICES.md", out / "THIRD_PARTY_NOTICES.md")
    # uv run --with는 환경을 겹친다. 첫 site-packages가 이 프로젝트 것이 아니다
    places = [Path(p) for p in dict.fromkeys([*site.getsitepackages(), *sys.path]) if p]
    copies = {
        "_soundfile_data/COPYING": "LGPL-2.1.txt",
        "soundfile-*.dist-info/LICENSE": "soundfile-LICENSE.txt",
        "soxr-*.dist-info/licenses/LICENSE.txt": "soxr-LICENSE.txt",
        "soxr-*.dist-info/licenses/COPYING.LGPL": "soxr-COPYING.LGPL.txt",
        "soxr-*.dist-info/licenses/LICENSE-libsoxr.txt": "soxr-libsoxr.txt",
        "soxr-*.dist-info/licenses/LICENSE-PFFFT.txt": "soxr-PFFFT.txt",
        "numpy-*.dist-info/licenses/LICENSE.txt": "numpy-LICENSE.txt",
    }
    for pattern, name in copies.items():
        found = sorted(
            {f.resolve() for d in places if d.is_dir() for f in d.glob(pattern)}
        )
        if len(found) != 1:
            sys.exit(f"라이선스 파일을 찾지 못했다: {pattern}")
        shutil.copy(found[0], out / name)
    return out


def main() -> int:
    """화면을 만들고, 묶고, 판 번호를 적고, 임시 서명하고, 파일을 본다."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True, help="예: 1.0.0. 태그에서 v를 뺀 것")
    ap.add_argument("--skip-screen", action="store_true", help="화면은 이미 만들었다")
    args = ap.parse_args()
    if sys.platform != "darwin":
        sys.exit("맥에서만 만든다")
    if not args.skip_screen:
        run("pnpm", "install", "--frozen-lockfile", cwd=FRONT)
        run("pnpm", "run", "build", cwd=FRONT)
    work = BACKEND / ".build" / "work"
    dist = BACKEND / ".build" / "dist"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(dist, ignore_errors=True)
    icns = icon(work)
    notices = licenses(work)
    run(
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--name",
        "Ptah",
        "--icon",
        icns,
        "--osx-bundle-identifier",
        BUNDLE_ID,
        "--workpath",
        work,
        "--distpath",
        dist,
        "--specpath",
        work,
        "--add-data",
        f"{FRONT / 'dist'}:screen",
        "--add-data",
        f"{notices}:licenses",
        # 48kHz로 맞추는 도구(ADR-0014). 사용자 맥의 Homebrew에 기대지 않는다
        "--collect-all",
        "_soundfile_data",
        "--collect-all",
        "soxr",
        "--hidden-import",
        "soundfile",
        # 오라클 thin 모드는 cryptography를 실행 중에 불러온다(정적 분석이 못 찾음)
        "--collect-submodules",
        "cryptography",
        "--collect-all",
        "oracledb",
        "--collect-data",
        "ptah",
        "--collect-all",
        "kiwipiepy_model",
        "--collect-all",
        "kiwipiepy",
        "--collect-all",
        "webview",
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.protocols.http.h11_impl",
        "--hidden-import",
        "uvicorn.lifespan.on",
        HERE / "launch.py",
    )
    app = dist / "Ptah.app"
    info = app / "Contents" / "Info.plist"
    plist = plistlib.loads(info.read_bytes())
    plist |= {
        "CFBundleShortVersionString": args.version,
        "CFBundleVersion": args.version,
        "CFBundleDisplayName": "Ptah",
        "NSHumanReadableCopyright": "MIT",
        "LSMinimumSystemVersion": "13.0",
        # 처음 SSD를 열 때 macOS가 묻는 창에 보일 까닭
        "NSRemovableVolumesUsageDescription": (
            "외장 SSD에서 고른 곡 파일(mp3, 가사, 앨범아트, 목록)을 읽고,"
            " 다 넣은 뒤 지웁니다."
        ),
    }
    info.write_bytes(plistlib.dumps(plist))
    # 서명 없이 만든 앱도 묶음째 임시 서명(ad-hoc)을 해야 애플 실리콘에서 열린다
    run("codesign", "--force", "--deep", "--sign", "-", app)
    if bad := audit(app):
        print("✕ 앱에 들어가면 안 되는 파일:", *bad[:20], sep="\n  ")
        return 1
    files = sum(1 for p in app.rglob("*") if p.is_file())
    size = sum(p.stat().st_size for p in app.rglob("*") if p.is_file())
    print(f"✓ {app} 파일 {files}개, {size / 1e6:.0f}MB, 넣으면 안 되는 파일 없음")
    return 0


if __name__ == "__main__":
    sys.exit(main())
