"""명령줄 입구. DB를 바꾼 명령은 끝에 SSD로 백업한다."""

import argparse
import sys
from pathlib import Path

from . import db
from .home import NoHome, find_home, folders, set_folders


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
            "SELECT count(*), count(*) FILTER (WHERE lyrics_made IS NULL) FROM track"
        ).fetchone()
    assert row is not None
    print(f"✓ 곡 {row[0]}, 다듬을 가사 {row[1]}")
    dumps = db.backups(home) if home else []
    print(f"✓ 마지막 백업 {dumps[-1].name}" if dumps else "! 백업이 없습니다")
    return 0


def _folders(paths: list[Path]) -> int:
    home = find_home()
    where = set_folders(home, *paths) if paths else folders(home)
    print(f"가져올 곳 {where.raw}")
    print(f"완성할 곳 {where.done}")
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
    where = sub.add_parser("folders", help="가져올 곳과 완성할 곳을 보거나 바꾼다")
    where.add_argument("paths", type=Path, nargs="*", metavar="폴더")
    args = ap.parse_args(argv)
    if args.command == "folders" and len(args.paths) not in (0, 2):
        ap.error("가져올 곳과 완성할 곳을 함께 적으세요")
    try:
        if args.command == "up":
            return _up()
        return _folders(args.paths)
    except (NoHome, db.DbProblem) as e:
        print(f"✕ {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
