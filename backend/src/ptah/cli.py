"""명령줄 입구. 화면과 같은 함수를 부른다. 원본은 Cloudflare에 있다(ADR-0011)."""

import argparse
import io
import sys
import threading
from collections import Counter
from collections.abc import Callable
from itertools import islice
from pathlib import Path

from . import cloud, golden
from .cloud import CloudProblem, Store
from .export import existing, export, finished
from .finish import finish_all
from .gemma import JUDGE, MODEL, ModelOff, ask_gemma, ask_judge, serving, unload
from .ingest import Basket, Planned, Problem
from .judge import VERDICTS, judge_all
from .register import (
    changes,
    keep_word,
    polish_all,
    polish_left,
    relayout_all,
    save,
    unverified,
    verify,
)
from .turn import Busy, one_at_a_time

type Say = Callable[[str], None]  # 명령의 출력. 화면은 진행 기록에 모은다
type Progress = Callable[[str, int, int | None], None]  # (지금 곡, 한 수, 모두)

# 앱 창에서 "지금 멈추기"를 고르면 선다. 곡과 곡 사이에서 서므로 끝난 곡은 남는다
STOP = threading.Event()


def _stop_here() -> None:
    if STOP.is_set():
        raise KeyboardInterrupt


def _quiet(_name: str, _done: int, _total: int | None) -> None:
    return None


def _up(say: Say = print) -> int:
    store = cloud.connect()
    gone = store.cleanup()
    row = store.one("status")
    assert row is not None
    say(
        f"✓ 곡 {row['songs']}, 확인할 곡 {row['unverified']},"
        f" 다듬을 가사 {row['unpolished']}"
    )
    used = store.usage()
    say(
        f"✓ 파일 {used['files']}개, {used['bytes'] / 1e9:.2f}GB"
        f" (막는 한도 {used['block'] / 1e9:.1f}GB)"
    )
    if gone["deleted"]:
        say(f"✓ 7일 넘게 쓰지 않은 파일 {gone['deleted']}개를 지움")
    return 0


def known(store: Store) -> set[tuple[str, str]]:
    """보관함에 있는 곡의 (가수, 곡명) 소문자 열쇠."""
    return {(r["artist"].lower(), r["title"].lower()) for r in store.rows("songs")}


def ingest(
    basket: Basket,
    write: bool,
    say: Say = print,
    *,
    over: bool = False,
    progress: Progress = _quiet,
) -> int:
    """모은 파일로 곡을 넣는다. 안 맞는 곡이 하나라도 있으면 아무것도 넣지 않는다.

    Raises:
        cloud.Over: R2 사용량이 한도를 넘는다. over를 참으로 다시 부르면 넘긴다.
    """
    store = cloud.connect()
    plan = basket.plan(known(store))
    for name, why in plan.refused:
        say(f"✕ {name}: {why}")
    for s in plan.bad():
        title = f"{s.entry.artist} - {s.entry.title}" if s.entry else s.line
        for why in s.problems:
            say(f"✕ {title}: {why}")
    for p in plan.files:
        if p.id in plan.unused:
            say(f"! 짝이 없는 파일: {p.name}")
    if not plan.ready:
        bad = len(plan.bad())
        say(f"{bad}곡이 안 맞아요. 아직 넣지 않았어요" if bad else "넣을 곡이 없어요")
        return 1
    if not write:
        say(f"넣을 곡 {len(plan.songs)}. 넣으려면 --write")
        return 0
    if not over:
        _check_room(store, plan.songs)
    done: Counter[str] = Counter()
    total = len(plan.songs)
    for no, s in enumerate(plan.songs, 1):
        _stop_here()
        assert s.entry is not None
        name = f"{s.entry.artist} - {s.entry.title}"
        progress(name, no - 1, total)
        try:
            done[save(store, s, over=over)] += 1
        except cloud.Refused:
            done["실패"] += 1
            say(
                f"✕ {name}: 같은 곡이 이미 있거나"
                " 적은 값이 규칙에 맞지 않아 넣지 않았어요"
            )
        except Problem as e:
            done["실패"] += 1
            say(f"✕ {name}: {e}")
        progress(name, no, total)
    say(", ".join(f"{k} {done[k]}" for k in ("새로 넣음", "고침", "그대로", "실패")))
    return 1 if done["실패"] else 0


def _check_room(store: Store, songs: list[Planned]) -> None:
    """올리기 전에 한도를 본다. 넘으면 한 곡도 넣지 않는다.

    Raises:
        cloud.Over: 올릴 파일을 더하면 한도를 넘는다.
    """
    used = store.usage()
    paths = {p.path for s in songs for p in (s.mp3, s.art) if p and p.path}

    def size(path: Path) -> int:
        try:
            return path.stat().st_size
        except OSError:
            return 0  # 넣을 때 까닭을 보인다

    if used["bytes"] + sum(size(p) for p in paths) <= used["block"]:
        return
    # 이미 올린 파일은 다시 올리지 않으니 빼고 센다. 한도 가까이에서만 지문을 잰다
    new = 0
    for path in paths:
        try:
            if store.one("file", file_key=cloud.sha256_file(path)) is None:
                new += size(path)
        except OSError:
            continue
    if used["bytes"] + new > used["block"]:
        raise cloud.Over(cloud.OVER)


def _add(paths: list[Path], write: bool, say: Say = print, over: bool = False) -> int:
    basket = Basket()
    basket.add_paths(paths)
    return ingest(basket, write, say, over=over)


def _unjudged(store: Store) -> int:
    row = store.one("unjudged")
    return int(row["n"]) if row else 0


def _lyrics(
    limit: int | None = None, say: Say = print, progress: Progress = _quiet
) -> int:
    store = cloud.connect()
    changed = failed = judged = 0
    stopped = ""
    model = f"{MODEL} {JUDGE}"
    # 띄어쓰기와 줄 규칙만 바뀐 곡은 모델 없이 다시 만든다
    if redone := relayout_all(store, model):
        say(f"다시 만든 곡 {redone} (모델 없이)")
    if not polish_left(store, model) and not _unjudged(store):
        return 0
    total = polish_left(store, model)
    if limit is not None:
        total = min(total, limit)
    try:
        with serving():
            songs = islice(polish_all(store, ask_gemma(), model), limit)
            for no, song in enumerate(songs, 1):
                _stop_here()
                progress(song.name, no, total)
                if song.result is None:
                    failed += 1
                    say(f"✕ {no}/{total} {song.name}: {song.why}")
                    continue
                changed += 1
                say(f"✓ {no}/{total} {song.name}")
            if changed:
                unload(MODEL)
            asks = _unjudged(store)
            for judged, one in enumerate(judge_all(store, ask_judge()), 1):
                _stop_here()
                progress(one.name, judged, asks)
                say(
                    f"{judged}/{asks} {one.verdict}"
                    f"  {one.before} → {one.after}  ({one.name})"
                )
            if judged:
                unload(JUDGE)
    except ModelOff as e:
        stopped = f"✕ {e}. 고치고 다시 돌리면 이어서 해요"
    except KeyboardInterrupt:
        stopped = "! 멈췄어요. 다시 돌리면 이어서 해요"
    if stopped:
        say(stopped)
    return 1 if failed or stopped else 0


def _mp3(say: Say = print, progress: Progress = _quiet) -> int:
    from .finish import ready

    store = cloud.connect()
    did: Counter[str] = Counter()
    todo = ready(store)
    try:
        for no, made in enumerate(finish_all(store, todo), 1):
            _stop_here()
            progress(made.name, no, len(todo))
            did[made.did] += 1
            for note in made.notes:
                say(f"{'✕' if made.did == '실패' else '!'} {made.name}: {note}")
    except KeyboardInterrupt:
        say("! 멈췄어요. 다시 돌리면 이어서 해요")
        return 1
    say(", ".join(f"{k} {did[k]}" for k in ("만듦", "고침", "그대로", "실패")))
    return 1 if did["실패"] else 0


def _run(paths: list[Path], say: Say = print) -> int:
    """넣고, 확인 도장이 있는 곡만 완성까지 간다."""
    bad = [_add(paths, True, say=say) if paths else 0, _lyrics(say=say), _mp3(say=say)]
    left = len(unverified(cloud.connect()))
    if left:
        say(f"! 확인을 기다리는 곡 {left}. ptah unverified로 봐요")
    return 1 if any(bad) or left else 0


def export_songs(
    folder: Path,
    ids: list[int] | None,
    overwrite: bool,
    say: Say = print,
    progress: Progress = _quiet,
) -> int:
    """완성본을 폴더로 받는다. 덮어쓰지 않으면 이미 있는 파일은 건너뛴다."""
    store = cloud.connect()
    items = finished(store, ids)
    if not items:
        say("✕ 내보낼 완성 mp3가 없어요")
        return 1
    did: Counter[str] = Counter()
    for no, sent in enumerate(export(store, items, folder, overwrite=overwrite), 1):
        _stop_here()
        progress(sent.name, no, len(items))
        did[sent.did] += 1
        if sent.why:
            say(f"{'✕' if sent.did == '실패' else '!'} {sent.name}: {sent.why}")
    say(", ".join(f"{k} {did[k]}" for k in ("받음", "건너뜀", "실패")))
    return 1 if did["실패"] else 0


def _export(folder: Path, names: list[str], overwrite: bool, say: Say = print) -> int:
    """곡은 `가수 - 곡명`이나 `곡명/가수`로 고른다(번호는 보이지 않는다, ADR-0014)."""
    store = cloud.connect()
    ids: list[int] = []
    if names:
        done = {
            (str(r["artist"]).lower(), str(r["title"]).lower()): int(r["track_id"])
            for r in store.rows("finished")
        }
        if missing := [n for n in names if _name(n) not in done]:
            say("✕ 내보낼 완성 mp3가 없어요: " + ", ".join(missing))
            return 1
        ids = [done[_name(n)] for n in names]
    items = finished(store, ids or None)
    if (clash := existing(items, folder)) and not overwrite:
        say(f"! 이미 있는 파일 {len(clash)}개는 건너뛰어요. 바꾸려면 --overwrite")
    return export_songs(folder, ids or None, overwrite, say)


def _changes(say: Say = print) -> int:
    found = changes(cloud.connect())
    for c in found:
        mark = "? " if c.unsure else ""
        say(f"{mark}{c.before} → {c.after}  ({c.songs}곡)  {c.where}")
    say(f"바뀐 말 {len(found)}가지. 틀린 것은 ptah keep '<쓸 모양>'")
    return 0


def _label(count: int) -> int:
    """바뀐 말을 하나씩 보여 주고 맞는지 묻는다. 답은 골든셋에 적는다."""
    pairs = golden.read()
    known = {(p.before, p.after) for p in pairs}
    todo = [c for c in changes(cloud.connect()) if (c.before, c.after) not in known]
    done = 0
    try:
        for c in todo[:count]:
            print(f"\n{c.before} → {c.after}\n    {c.where}")
            answer = input("맞으면 o, 틀리면 x, 건너뛰려면 Enter: ").strip().lower()
            if answer in ("o", "x"):
                pairs.append(golden.Pair(c.before, c.after, answer == "o"))
                done += 1
    except KeyboardInterrupt, EOFError:
        print()
    golden.write(pairs)
    print(f"✓ 골든셋에 {done}개 더함. 모두 {len(golden.read())}개")
    return 0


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


def _unverified(say: Say = print) -> int:
    """곡 번호는 보이지 않는다(ADR-0014). 노래 목록 모양의 한 줄만 보인다."""
    for _track_id, line in unverified(cloud.connect()):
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
    store = cloud.connect()
    waiting = {_name(line): track_id for track_id, line in unverified(store)}
    missing = [n for n in names if _name(n) not in waiting]
    if missing:
        say("✕ 확인을 기다리는 곡에 없어 아무것도 찍지 않았어요: " + ", ".join(missing))
        return 1
    ids = sorted({waiting[_name(n)] for n in names})
    if verify(store, ids):
        say("✕ 그사이 없어진 곡이 있어 아무것도 찍지 않았어요")
        return 1
    say(f"✓ 확인 {len(ids)}, 남은 곡 {len(unverified(store))}")
    return 0


def _keep(word: str, say: Say = print) -> int:
    again = keep_word(cloud.connect(), word)
    say(f"다시 다듬을 곡 {again}. ptah lyrics를 돌려 주세요")
    return 0


def main(argv: list[str] | None = None) -> int:
    """`just ptah <명령>`이 부른다."""
    # 파이프로 받아도 한 줄씩 바로 보이게 한다. 기본은 끝날 때 한꺼번에 나온다
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)
    ap = argparse.ArgumentParser(prog="ptah")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser(
        "up", help="Cloudflare에 붙어 곡 수와 사용량을 보고, 안 쓰는 파일을 치운다"
    )
    add = sub.add_parser(
        "add", help="고른 파일(목록, 가사, mp3, 앨범아트)로 곡을 넣는다"
    )
    add.add_argument("paths", type=Path, nargs="+", metavar="파일")
    add.add_argument("--write", action="store_true", help="실제로 넣는다")
    add.add_argument(
        "--over", action="store_true", help="사용량 한도(9.8GB)를 넘겨도 올린다"
    )
    some = sub.add_parser("lyrics", help="아직 다듬지 않은 가사를 다듬는다")
    some.add_argument("--limit", type=int, help="앞에서부터 이만큼만")
    sub.add_parser("mp3", help="다듬은 곡을 완성된 mp3로 만들고 검사한다")
    run = sub.add_parser("run", help="넣기, 가사, mp3를 이어서 한다")
    run.add_argument("paths", type=Path, nargs="*", metavar="파일")
    out = sub.add_parser("export", help="완성된 mp3를 폴더로 받는다")
    out.add_argument("folder", type=Path)
    out.add_argument(
        "names", nargs="*", metavar="곡", help="'가수 - 곡명'. 없으면 전부"
    )
    out.add_argument(
        "--overwrite", action="store_true", help="같은 이름의 파일을 바꾼다"
    )
    sub.add_parser("changes", help="가사에서 바뀐 말을 모아 본다")
    keep = sub.add_parser("keep", help="이 말은 늘 이 모양으로 쓴다")
    keep.add_argument("word")
    label = sub.add_parser("label", help="바뀐 말이 맞는지 답해 골든셋을 만든다")
    label.add_argument("--count", type=int, default=100)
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
        if args.command == "up":
            return _up()
        if args.command == "oracle-setup":
            from .setup_oracle import main as setup_main

            return setup_main(["--check"] if args.check else [])
        if args.command in _CHANGES_SONGS and (args.command != "add" or args.write):
            with one_at_a_time(f"명령줄의 {args.command}"):
                return _changing(args)
        return _reading(args)
    except cloud.Over as e:
        print(f"✕ {e}. 넘겨도 되면 --over를 붙여 다시 해 주세요")
        return 1
    except (Problem, CloudProblem, Busy) as e:
        print(f"✕ {e}")
        return 1


# 곡을 바꾸는 명령. 화면 서버의 일과 겹쳐 돌지 않게 차례를 잡는다(turn.take_turn)
_CHANGES_SONGS = ("add", "lyrics", "mp3", "run", "keep")


def _changing(args: argparse.Namespace) -> int:
    if args.command == "add":
        return _add(args.paths, args.write, over=args.over)
    if args.command == "mp3":
        return _mp3()
    if args.command == "run":
        return _run(args.paths)
    if args.command == "keep":
        return _keep(args.word)
    return _lyrics(args.limit)


def _reading(args: argparse.Namespace) -> int:
    if args.command == "add":
        return _add(args.paths, args.write)
    if args.command == "export":
        return _export(args.folder, args.names, args.overwrite)
    if args.command == "label":
        return _label(args.count)
    if args.command == "golden":
        return _golden()
    if args.command == "unverified":
        return _unverified()
    if args.command == "verify":
        return _verify(args.names)
    return _changes()


if __name__ == "__main__":
    sys.exit(main())
