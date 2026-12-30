"""명령줄 입구. 화면과 같은 보관함(오라클)을 쓴다(ADR-0013).

곡을 넣고 고치는 일은 앱 화면에서 한다. 명령줄에는 앱 켜기, 오라클 준비,
마이그레이션(`migrate`), 골든셋 재기, 확인 도장(`unverified`, `verify`)만 남았다.
"""

import argparse
import io
import sys
from collections.abc import Callable

from . import golden
from .gemma import JUDGE, ModelOff, ask_judge, serving
from .judge import VERDICTS
from .library import Library, LibraryProblem
from .oracle import Asleep, Offline

type Say = Callable[[str], None]  # 명령의 출력

OFFLINE = "인터넷에 연결되지 않았어요"


def open_library() -> Library:
    """키체인의 값으로 진짜 오라클에 붙는다. 시험은 이것을 바꾼다."""
    from .oracle import Database

    database = Database()
    database.open()
    return Library(database.connect)


def _golden() -> int:
    """띄어쓰기 규칙과 판정자를 골든셋으로 잰다."""
    pairs = golden.read()
    misses = golden.spacing_misses(pairs)
    for p in misses:
        said = "맞음" if p.right else "틀림"
        print(f"✕ {p.before}: 규칙 {golden.space(p.before)}, 사람 {p.after} {said}")
    print(f"띄어쓰기 {sum(p.spacing_only for p in pairs)}개 중 어긋남 {len(misses)}")
    try:
        with serving():
            got = golden.score(pairs, ask_judge())
    except ModelOff as e:
        print(f"✕ {e}")
        return 1
    print(f"판정자 {JUDGE}, {got.total()}개")
    for right, what in ((True, "맞는 것을"), (False, "틀린 것을")):
        print(f"  {what}: " + ", ".join(f"{v} {got[right, v]}" for v in VERDICTS))
    return 1 if misses else 0


def unverified(lib: Library) -> list[tuple[int, str]]:
    """아직 정답과 견주지 않은 곡의 번호와 노래 목록 모양의 한 줄."""
    return [
        (
            int(r["track_id"]),
            f"{r['title']}/{r['artist']}//{r['album']}///"
            f"{int(r['seconds']) // 60}:{int(r['seconds']) % 60:02}////{r['source']}",
        )
        for r in lib.songs()
        if not r["verified"]
    ]


def _unverified(say: Say = print) -> int:
    """곡 번호는 보이지 않는다(ADR-0014). 노래 목록 모양의 한 줄만 보인다."""
    for _track_id, line in unverified(open_library()):
        say(line)
    return 0


def _name(text: str) -> tuple[str, str]:
    """`곡명/가수...` 줄이나 `가수 - 곡명`을 (가수, 곡명) 열쇠로."""
    if "/" in text:
        title, artist = text.split("/")[:2]
    elif " - " in text:
        artist, title = text.split(" - ", 1)
    else:
        return ("", text.strip().lower())
    return (artist.strip().lower(), title.strip().lower())


def _verify(names: list[str], say: Say = print) -> int:
    """`ptah unverified`가 보인 줄(또는 `가수 - 곡명`)로 곡을 고른다."""
    lib = open_library()
    waiting = {_name(line): track_id for track_id, line in unverified(lib)}
    missing = [n for n in names if _name(n) not in waiting]
    if missing:
        say("✕ 확인을 기다리는 곡에 없어 아무것도 찍지 않았어요: " + ", ".join(missing))
        return 1
    ids = sorted({waiting[_name(n)] for n in names})
    if lib.verify(ids):
        say("✕ 그사이 없어진 곡이 있어 아무것도 찍지 않았어요")
        return 1
    say(f"✓ 확인 {len(ids)}, 남은 곡 {len(unverified(lib))}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """`just ptah <명령>`이 부른다."""
    # 파이프로 받아도 한 줄씩 바로 보이게 한다. 기본은 끝날 때 한꺼번에 나온다
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)
    ap = argparse.ArgumentParser(prog="ptah")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("golden", help="골든셋으로 띄어쓰기 규칙과 판정자를 잰다")
    sub.add_parser("unverified", help="확인 도장이 없는 곡을 보여 준다")
    stamp = sub.add_parser("verify", help="정답과 견준 곡에 확인 도장을 찍는다")
    stamp.add_argument(
        "names", nargs="+", metavar="곡", help="unverified가 보인 줄이나 '가수 - 곡명'"
    )
    sub.add_parser("serve", help="화면을 연다(127.0.0.1에서만)")
    sub.add_parser("app", help="맥 앱 창으로 연다. 창을 닫으면 모두 꺼진다")
    setup = sub.add_parser(
        "oracle-setup", help="오라클 자원을 만들거나 확인한다(브라우저 로그인으로)"
    )
    setup.add_argument("--check", action="store_true", help="만들지 않고 확인만")
    sub.add_parser(
        "migrate",
        help="키체인의 지갑과 표 주인 비밀번호로 표 모양만 맞춘다",
    )
    args = ap.parse_args(argv)
    try:
        if args.command == "app":
            from .app import main as app

            return app()
        if args.command == "serve":
            from .server import PORT, serve

            print(f"✓ 화면: http://127.0.0.1:{PORT}")
            serve()
            return 0
        if args.command == "oracle-setup":
            from .setup_oracle import main as setup_main

            return setup_main(["--check"] if args.check else [])
        if args.command == "migrate":
            from .setup_oracle import migrate_only

            return migrate_only()
        if args.command == "golden":
            return _golden()
        if args.command == "unverified":
            return _unverified()
        return _verify(args.names)
    except Offline:
        print(f"✕ {OFFLINE}")
        return 1
    except (Asleep, LibraryProblem) as e:
        print(f"✕ {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
