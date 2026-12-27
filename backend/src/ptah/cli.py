"""명령줄 입구. DB를 바꾼 명령은 끝에 SSD로 백업한다."""

import argparse
import io
import sqlite3
import sys
import threading
from collections import Counter
from collections.abc import Callable
from itertools import islice
from pathlib import Path

from . import db, golden
from .finish import finish_all, strangers
from .gemma import JUDGE, MODEL, ModelOff, ask_gemma, ask_judge, serving, unload
from .home import NoHome, find_home, folders, set_folders
from .inbox import Problem, read_inbox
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

type Say = Callable[[str], None]  # 명령의 출력. 화면은 진행 기록에 모은다

# 앱 창에서 "지금 멈추기"를 고르면 선다. 곡과 곡 사이에서 서므로 끝난 곡은 남는다
STOP = threading.Event()


def _stop_here() -> None:
    if STOP.is_set():
        raise KeyboardInterrupt


def _home_or_none() -> Path | None:
    try:
        return find_home()
    except NoHome:
        return None


def _up(say: Say = print) -> int:
    home = _home_or_none()
    say(f"✓ DB: {db.prepare(home)}")
    with db.connect() as conn:
        row = conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE verified_at IS NULL),"
            " count(*) FILTER (WHERE lyrics_made IS NULL) FROM track"
        ).fetchone()
    assert row is not None
    say(f"✓ 곡 {row[0]}, 확인할 곡 {row[1]}, 다듬을 가사 {row[2]}")
    dumps = db.backups(home) if home else []
    say(f"✓ 마지막 백업 {dumps[-1].name}" if dumps else "! 백업이 없습니다")
    return 0


def _add(folder: Path | None, write: bool, say: Say = print) -> int:
    home = find_home()
    report = read_inbox(folder or folders(home).raw)
    for no, name, why in report.problems:
        say(f"✕ {no}번째 줄 {name}: {why}")
    if not write:
        ok, bad = len(report.songs), len(report.problems)
        say(f"넣을 곡 {ok}, 고칠 곡 {bad}. 저장하려면 --write")
        return 0
    done: Counter[str] = Counter()
    with db.connect() as conn:
        for song in report.songs:
            try:
                done[save(conn, song)] += 1
            except sqlite3.IntegrityError as e:
                done["실패"] += 1
                name = f"{song.entry.artist} - {song.entry.title}"
                say(f"✕ {name}: DB가 거부했습니다. {e}")
    counts = ", ".join(
        f"{k} {done[k]}" for k in ("새로 넣음", "고침", "그대로", "실패")
    )
    say(f"{counts}, 못 읽음 {len(report.problems)}")
    if done["새로 넣음"] or done["고침"]:
        say(f"✓ 백업 {db.backup(home).name}")
    return 1 if done["실패"] or report.problems else 0


def _unjudged(conn: db.Conn) -> int:
    row = conn.execute(
        "SELECT count(*) FROM lyrics_edit WHERE applied AND verdict IS NULL"
    ).fetchone()
    return row[0] if row else 0


def _lyrics(limit: int | None = None, say: Say = print) -> int:
    home = find_home()
    changed = failed = judged = 0
    stopped = ""
    model = f"{MODEL} {JUDGE}"
    with db.connect() as conn:
        # 띄어쓰기와 줄 규칙만 바뀐 곡은 모델 없이 다시 만든다
        if redone := relayout_all(conn, model):
            say(f"다시 만든 곡 {redone} (모델 없이)")
        if not polish_left(conn, model) and not _unjudged(conn):
            if redone:
                say(f"✓ 백업 {db.backup(home).name}")
            return 0
        total = polish_left(conn, model)
        if limit is not None:
            total = min(total, limit)
        try:
            with serving():
                songs = islice(polish_all(conn, ask_gemma(), model), limit)
                for no, song in enumerate(songs, 1):
                    _stop_here()
                    if song.result is None:
                        failed += 1
                        say(f"✕ {no}/{total} {song.name}: {song.why}")
                        continue
                    changed += 1
                    say(f"✓ {no}/{total} {song.name}")
                if changed:
                    unload(MODEL)
                asks = _unjudged(conn)
                for judged, one in enumerate(judge_all(conn, ask_judge()), 1):
                    _stop_here()
                    say(
                        f"{judged}/{asks} {one.verdict}"
                        f"  {one.before} → {one.after}  ({one.name})"
                    )
                if judged:
                    unload(JUDGE)
        except ModelOff as e:
            stopped = f"✕ {e}. 고치고 다시 돌리면 이어서 합니다"
        except KeyboardInterrupt:
            stopped = "! 멈췄습니다. 다시 돌리면 이어서 합니다"
    if changed or judged:
        say(f"✓ 백업 {db.backup(home).name}")
    if stopped:
        say(stopped)
    return 1 if failed or stopped else 0


def _mp3(say: Say = print) -> int:
    where = folders(find_home())
    did: Counter[str] = Counter()
    with db.connect() as conn:
        try:
            for made in finish_all(conn, where):
                _stop_here()
                did[made.did] += 1
                for note in made.notes:
                    say(f"{'✕' if made.did == '실패' else '!'} {made.name}: {note}")
        except KeyboardInterrupt:
            say("! 멈췄습니다. 다시 돌리면 이어서 합니다")
            return 1
        for name in strangers(conn, where):
            say(f"! DB에 없는 파일: {name}")
    say(", ".join(f"{k} {did[k]}" for k in ("만듦", "고침", "그대로", "실패")))
    return 1 if did["실패"] else 0


def _run(say: Say = print) -> int:
    """넣고, 확인 도장이 있는 곡만 완성까지 간다."""
    bad = [
        _add(None, True, say=say),
        _lyrics(say=say),
        _mp3(say=say),
    ]
    with db.connect() as conn:
        left = len(unverified(conn))
    if left:
        say(f"! 확인을 기다리는 곡 {left}. just ptah unverified로 봅니다")
    return 1 if any(bad) or left else 0


def _folders(paths: list[Path], say: Say = print) -> int:
    home = find_home()
    where = set_folders(home, *paths) if paths else folders(home)
    say(f"가져올 곳 {where.raw}")
    say(f"완성할 곳 {where.done}")
    return 0


def _changes(say: Say = print) -> int:
    with db.connect() as conn:
        found = changes(conn)
    for c in found:
        mark = "? " if c.unsure else ""
        say(f"{mark}{c.before} → {c.after}  ({c.songs}곡)  {c.where}")
    say(f"바뀐 말 {len(found)}가지. 틀린 것은 ptah keep '<쓸 모양>'")
    return 0


def _label(count: int) -> int:
    """바뀐 말을 하나씩 보여 주고 맞는지 묻는다. 답은 골든셋에 적는다."""
    pairs = golden.read()
    known = {(p.before, p.after) for p in pairs}
    with db.connect() as conn:
        todo = [c for c in changes(conn) if (c.before, c.after) not in known]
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
    with db.connect() as conn:
        left = unverified(conn)
    for track_id, line in left:
        say(f"{track_id}\t{line}")
    return 0


def _verify(track_ids: list[int], say: Say = print) -> int:
    home = find_home()
    with db.connect() as conn:
        if missing := verify(conn, track_ids):
            say(f"✕ 없는 번호라 아무것도 찍지 않았습니다: {missing}")
            return 1
        left = len(unverified(conn))
    say(f"✓ 확인 {len(set(track_ids))}, 남은 곡 {left}")
    say(f"✓ 백업 {db.backup(home).name}")
    return 0


def _keep(word: str, say: Say = print) -> int:
    home = find_home()
    with db.connect() as conn:
        again = keep_word(conn, word)
    say(f"다시 다듬을 곡 {again}. ptah lyrics를 돌리세요")
    say(f"✓ 백업 {db.backup(home).name}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """`just ptah <명령>`이 부른다."""
    # 파이프로 받아도 한 줄씩 바로 보이게 한다. 기본은 끝날 때 한꺼번에 나온다
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)
    ap = argparse.ArgumentParser(prog="ptah")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("up", help="DB를 준비한다. 비어 있으면 백업에서 되살린다")
    add = sub.add_parser("add", help="노래raw의 곡을 DB에 넣는다")
    add.add_argument("folder", type=Path, nargs="?", help="기본은 SSD의 노래raw")
    add.add_argument("--write", action="store_true", help="실제로 저장한다")
    some = sub.add_parser("lyrics", help="아직 다듬지 않은 가사를 다듬는다")
    some.add_argument("--limit", type=int, help="앞에서부터 이만큼만")
    sub.add_parser("mp3", help="다듬은 곡을 완성된 mp3로 만들고 검사한다")
    sub.add_parser("run", help="넣기, 가사, mp3를 이어서 한다")
    where = sub.add_parser("folders", help="가져올 곳과 완성할 곳을 보거나 바꾼다")
    where.add_argument("paths", type=Path, nargs="*", metavar="폴더")
    sub.add_parser("changes", help="가사에서 바뀐 말을 모아 본다")
    keep = sub.add_parser("keep", help="이 말은 늘 이 모양으로 쓴다")
    keep.add_argument("word")
    label = sub.add_parser("label", help="바뀐 말이 맞는지 답해 골든셋을 만든다")
    label.add_argument("--count", type=int, default=100)
    sub.add_parser("golden", help="골든셋으로 띄어쓰기 규칙과 판정자를 잰다")
    sub.add_parser("unverified", help="확인 도장이 없는 곡을 보여 준다")
    stamp = sub.add_parser("verify", help="정답과 견준 곡에 확인 도장을 찍는다")
    stamp.add_argument("track_ids", type=int, nargs="+", metavar="번호")
    sub.add_parser("serve", help="화면을 연다(127.0.0.1에서만)")
    sub.add_parser("app", help="맥 앱 창으로 연다. 창을 닫으면 모두 꺼진다")
    args = ap.parse_args(argv)
    if args.command == "folders" and len(args.paths) not in (0, 2):
        ap.error("가져올 곳과 완성할 곳을 함께 적으세요")
    try:
        if args.command == "app":
            from .app import main as app

            return app()
        if args.command == "serve":
            from .api import PORT, serve

            print(f"✓ 화면: http://127.0.0.1:{PORT}")
            serve()
            return 0
        if args.command == "up":
            return _up()
        if args.command in _CHANGES_SONGS and (args.command != "add" or args.write):
            with db.one_at_a_time(f"명령줄의 {args.command}"):
                return _changing(args)
        return _reading(args)
    except (NoHome, Problem, FileNotFoundError, db.DbProblem, db.Busy) as e:
        print(f"✕ {e}")
        return 1


# 곡을 바꾸는 명령. 화면 서버의 일과 겹쳐 돌지 않게 차례를 잡는다(db.take_turn)
_CHANGES_SONGS = ("add", "lyrics", "mp3", "run", "keep")


def _changing(args: argparse.Namespace) -> int:
    if args.command == "add":
        return _add(args.folder, args.write)
    if args.command == "mp3":
        return _mp3()
    if args.command == "run":
        return _run()
    if args.command == "keep":
        return _keep(args.word)
    return _lyrics(args.limit)


def _reading(args: argparse.Namespace) -> int:
    if args.command == "add":
        return _add(args.folder, args.write)
    if args.command == "label":
        return _label(args.count)
    if args.command == "golden":
        return _golden()
    if args.command == "unverified":
        return _unverified()
    if args.command == "verify":
        return _verify(args.track_ids)
    if args.command == "folders":
        return _folders(args.paths)
    return _changes()


if __name__ == "__main__":
    sys.exit(main())
