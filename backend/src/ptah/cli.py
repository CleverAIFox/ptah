"""명령줄 입구. DB를 바꾼 명령은 끝에 SSD로 백업한다."""

import argparse
import sys
from collections import Counter
from pathlib import Path

import psycopg

from . import db
from .home import NoHome, find_home, folders, set_folders
from .inbox import Problem, read_inbox
from .register import save, unverified, verify


def _home_or_none() -> Path | None:
    try:
        return find_home()
    except NoHome:
        return None


def _up() -> int:
    home = _home_or_none()
    print(f"✓ DB: {db.prepare(home)}")
    with db.connect() as conn:
        row = conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE verified_at IS NULL),"
            " count(*) FILTER (WHERE lyrics_made IS NULL) FROM track"
        ).fetchone()
    assert row is not None
    print(f"✓ 곡 {row[0]}, 확인할 곡 {row[1]}, 다듬을 가사 {row[2]}")
    dumps = db.backups(home) if home else []
    print(f"✓ 마지막 백업 {dumps[-1].name}" if dumps else "! 백업이 없습니다")
    return 0


def _add(folder: Path | None, write: bool) -> int:
    home = find_home()
    report = read_inbox(folder or folders(home).raw)
    for no, name, why in report.problems:
        print(f"✕ {no}번째 줄 {name}: {why}")
    if not write:
        ok, bad = len(report.songs), len(report.problems)
        print(f"넣을 곡 {ok}, 고칠 곡 {bad}. 저장하려면 --write")
        return 0
    done: Counter[str] = Counter()
    with db.connect() as conn:
        for song in report.songs:
            try:
                done[save(conn, song)] += 1
            except psycopg.errors.IntegrityError as e:
                done["실패"] += 1
                why = e.diag.constraint_name or e
                name = f"{song.entry.artist} - {song.entry.title}"
                print(f"✕ {name}: DB가 거부했습니다. {why}")
    counts = ", ".join(
        f"{k} {done[k]}" for k in ("새로 넣음", "고침", "그대로", "실패")
    )
    print(f"{counts}, 못 읽음 {len(report.problems)}")
    if done["새로 넣음"] or done["고침"]:
        print(f"✓ 백업 {db.backup(home).name}")
    return 1 if done["실패"] or report.problems else 0


def _folders(paths: list[Path]) -> int:
    home = find_home()
    where = set_folders(home, *paths) if paths else folders(home)
    print(f"가져올 곳 {where.raw}")
    print(f"완성할 곳 {where.done}")
    return 0


def _unverified() -> int:
    with db.connect() as conn:
        left = unverified(conn)
    for track_id, line in left:
        print(f"{track_id}\t{line}")
    return 0


def _verify(track_ids: list[int]) -> int:
    home = find_home()
    with db.connect() as conn:
        if missing := verify(conn, track_ids):
            print(f"✕ 없는 번호라 아무것도 찍지 않았습니다: {missing}")
            return 1
        left = len(unverified(conn))
    print(f"✓ 확인 {len(set(track_ids))}, 남은 곡 {left}")
    print(f"✓ 백업 {db.backup(home).name}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """`just ptah <명령>`이 부른다.

    Args:
        argv: 명령줄 인자. 없으면 실제 명령줄을 읽는다.

    Returns:
        종료 코드. 멈춘 이유가 있으면 1.
    """
    ap = argparse.ArgumentParser(prog="ptah")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("up", help="DB를 준비한다. 비어 있으면 백업에서 되살린다")
    add = sub.add_parser("add", help="노래raw의 곡을 DB에 넣는다")
    add.add_argument("folder", type=Path, nargs="?", help="기본은 SSD의 노래raw")
    add.add_argument("--write", action="store_true", help="실제로 저장한다")
    where = sub.add_parser("folders", help="가져올 곳과 완성할 곳을 보거나 바꾼다")
    where.add_argument("paths", type=Path, nargs="*", metavar="폴더")
    sub.add_parser("unverified", help="확인 도장이 없는 곡을 보여 준다")
    stamp = sub.add_parser("verify", help="정답과 견준 곡에 확인 도장을 찍는다")
    stamp.add_argument("track_ids", type=int, nargs="+", metavar="번호")
    args = ap.parse_args(argv)
    if args.command == "folders" and len(args.paths) not in (0, 2):
        ap.error("가져올 곳과 완성할 곳을 함께 적으세요")
    try:
        if args.command == "up":
            return _up()
        if args.command == "add":
            return _add(args.folder, args.write)
        if args.command == "unverified":
            return _unverified()
        if args.command == "verify":
            return _verify(args.track_ids)
        return _folders(args.paths)
    except (NoHome, Problem, FileNotFoundError, db.DbProblem) as e:
        print(f"✕ {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
