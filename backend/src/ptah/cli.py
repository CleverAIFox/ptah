"""명령줄 입구. 명령은 뒤 이슈에서 하나씩 더한다."""

import argparse


def main(argv: list[str] | None = None) -> int:
    """명령줄을 읽고 해당 명령을 실행한다.

    Args:
        argv: 명령줄 인자. 없으면 실제 명령줄을 읽는다.

    Returns:
        종료 코드.
    """
    parser = argparse.ArgumentParser(
        prog="ptah", description="내 mp3 파일과 메타데이터 관리"
    )
    parser.parse_args(argv)
    parser.print_help()
    return 0
